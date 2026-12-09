/* Codes d'accès — carte « custom:code-pin-card ».
 * Actions protégées par un code personnel ; sur une tablette murale on choisit sa personne puis on tape son code.
 * Options : entities (liste), title, mon_code (true), gestion (false, administrateurs), journal (false, administrateurs).
 * Clavier UniFi Access (si réglé) : « Mon code » montre l'état du code au clavier du portail, et une fenêtre
 * s'ouvre d'elle-même sur le téléphone ou le PC de la personne quand son code doit être retapé (ou changé) pour le
 * clavier. Jamais sur une tablette murale. « Plus tard » : elle revient le lendemain.
 * Carte « custom:code-pin-comptes-card » (administrateurs) : personnes sans compte UniFi qui marche, comptes
 * candidats et bouton « Relier » (avec confirmation) → action code_pin.relier_compte, seulement au clic.
 */
const VERSION = "1.5.2";
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const IDLE_MS = 30000;

// État lisible d'un coup d'œil : famille de couleur selon le domaine et l'état.
const ETAT_CLASSE = (st) => {
  const d = st.entity_id.split(".")[0], v = st.state;
  if (v === "unavailable" || v === "unknown") return "indispo";
  if (d === "cover" || d === "valve") return ["open", "opening"].includes(v) ? "ouvert" : v === "closing" ? "ouvert" : "ferme";
  if (d === "lock") return ["unlocked", "open", "opening", "unlocking", "jammed"].includes(v) ? "ouvert" : "ferme";
  if (d === "alarm_control_panel") return v === "triggered" ? "alerte" : v.startsWith("armed") || v === "arming" ? "arme" : "desarme";
  if (d === "binary_sensor") return v === "on" ? "ouvert" : "ferme";
  return v === "on" ? "actif" : "inactif";
};
const DEPUIS = (iso) => {
  const t = Date.parse(iso || "");
  if (!t) return "";
  const s = Math.max(0, (Date.now() - t) / 1000);
  if (s < 60) return "à l'instant";
  if (s < 3600) return `depuis ${Math.round(s / 60)} min`;
  if (s < 86400) return `depuis ${Math.floor(s / 3600)} h ${String(Math.floor((s % 3600) / 60)).padStart(2, "0")}`;
  return `depuis le ${new Date(t).toLocaleDateString([], { day: "2-digit", month: "2-digit" })}`;
};

const CSS = `
:host { display:block; }
ha-card { padding: 12px 16px 16px; }
.titre { font-size: 1.15em; font-weight: 500; margin: 4px 0 10px; display:flex; align-items:center; gap:8px; }
.titre .mode { margin-left:auto; font-size:.72em; padding:2px 8px; border-radius:10px; background: var(--secondary-background-color); color: var(--secondary-text-color); }
.ligne { display:flex; align-items:center; gap:10px; padding:8px 0; border-top:1px solid var(--divider-color); flex-wrap:wrap; }
.ligne:first-of-type { border-top:none; }
.nom { flex:1 1 140px; min-width:0; }
.nom b { font-weight:500; display:block; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.nom small { color: var(--secondary-text-color); }
.ico { flex:0 0 40px; width:40px; height:40px; border-radius:50%; display:flex; align-items:center; justify-content:center;
  --c: var(--disabled-color, #9e9e9e); color: var(--c); background: color-mix(in srgb, var(--c) 18%, transparent); }
.etat { display:inline-block; font-weight:600; font-size:.95em; color: var(--c); margin-top:2px; }
.depuis { color: var(--secondary-text-color); font-size:.82em; margin-left:6px; }
.c-ouvert { --c: var(--state-cover-open-color, var(--warning-color, #e69500)); }
.c-ferme { --c: var(--success-color, #2e7d32); }
.c-arme { --c: var(--success-color, #2e7d32); }
.c-desarme { --c: var(--secondary-text-color, #757575); }
.c-alerte { --c: var(--error-color, #c62828); }
.c-actif { --c: var(--primary-color, #03a9f4); }
.c-inactif { --c: var(--secondary-text-color, #757575); }
.c-indispo { --c: var(--error-color, #c62828); }
.btns { display:flex; gap:6px; flex-wrap:wrap; }
button.b { font: inherit; font-size:.9em; border:1px solid var(--divider-color); background: var(--card-background-color); color: var(--primary-text-color);
  border-radius: 18px; padding: 6px 12px; cursor:pointer; min-height:36px; }
button.b.p { background: var(--primary-color); color: var(--text-primary-color, #fff); border-color: transparent; }
button.b.d { color: var(--error-color); }
button.b:disabled { opacity:.5; cursor:default; }
button.b:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 2px; }
.sec { margin-top: 14px; }
.sec h3 { font-size: .95em; font-weight: 500; margin: 0 0 6px; color: var(--secondary-text-color); }
.note { color: var(--secondary-text-color); font-size: .88em; margin: 6px 0; }
.warn { color: var(--warning-color, #e69500); }
.ok { color: var(--success-color, #2e7d32); }
.err { color: var(--error-color); }
.toast { margin-top:8px; padding:8px 10px; border-radius:8px; background: var(--secondary-background-color); font-size:.9em; }
table { width:100%; border-collapse: collapse; font-size:.85em; }
td, th { text-align:left; padding:4px 6px; border-top:1px solid var(--divider-color); vertical-align: top; }
th { color: var(--secondary-text-color); font-weight: 500; border-top: none; }
@media (max-width: 500px) { .opt { display:none; } }
`;

const MODAL_CSS = `
.fond { position:fixed; inset:0; background: rgba(0,0,0,.55); z-index: 9999; display:flex; align-items:center; justify-content:center; }
.boite { background: var(--card-background-color, #fff); color: var(--primary-text-color, #000); border-radius: 16px; width: min(360px, 94vw);
  max-height: 94vh; overflow:auto; padding: 18px 18px 14px; box-shadow: 0 8px 30px rgba(0,0,0,.35); font-family: var(--paper-font-body1_-_font-family, Roboto, sans-serif); }
.boite.secoue { animation: secoue .35s; }
@keyframes secoue { 20%,60% { transform: translateX(-8px) } 40%,80% { transform: translateX(8px) } }
h2 { margin: 0 0 4px; font-size: 1.15em; font-weight: 500; }
.sous { color: var(--secondary-text-color, #666); font-size:.9em; margin-bottom: 12px; }
.pers { display:grid; grid-template-columns: repeat(auto-fill, minmax(96px, 1fr)); gap: 10px; }
.pers button { border: 1px solid var(--divider-color, #ddd); background: none; border-radius: 12px; padding: 10px 4px; cursor:pointer; color: inherit; font: inherit; }
.pers button:focus-visible, .clav button:focus-visible { outline: 2px solid var(--primary-color, #03a9f4); }
.av { width:56px; height:56px; border-radius:50%; margin: 0 auto 6px; display:flex; align-items:center; justify-content:center;
  background: var(--primary-color, #03a9f4); color:#fff; font-size: 1.4em; overflow:hidden; }
.av img { width:100%; height:100%; object-fit:cover; }
.points { display:flex; justify-content:center; gap: 12px; margin: 6px 0 14px; min-height: 18px; }
.points span { width: 14px; height: 14px; border-radius: 50%; border: 2px solid var(--primary-color, #03a9f4); }
.points span.r { background: var(--primary-color, #03a9f4); }
.clav { display:grid; grid-template-columns: repeat(3, 1fr); gap: 10px; }
.clav button { font: inherit; font-size: 1.5em; min-height: 60px; border-radius: 14px; border: 1px solid var(--divider-color, #ddd);
  background: var(--secondary-background-color, #f3f3f3); color: inherit; cursor:pointer; touch-action: manipulation; }
.clav button.v { background: var(--primary-color, #03a9f4); color: #fff; border-color: transparent; }
.clav button:disabled { opacity: .4; cursor: default; }
.msg { min-height: 1.3em; text-align:center; margin: 0 0 10px; font-size: .92em; }
.msg.e { color: var(--error-color, #db4437); }
.msg.o { color: var(--success-color, #2e7d32); }
.pied { display:flex; justify-content: space-between; margin-top: 12px; }
.pied button { font: inherit; background:none; border:none; color: var(--primary-color, #03a9f4); cursor:pointer; padding: 8px; }
.intro { margin: 0 0 12px; font-size: .95em; line-height: 1.35; }
.fait { text-align:center; font-size: 3em; color: var(--success-color, #2e7d32); margin: 20px 0; }
`;

const ERREURS = {
  code_faux: (r) => `Code incorrect${r.essais != null ? ` — encore ${r.essais} essai${r.essais > 1 ? "s" : ""}` : ""}.`,
  bloque: (r) => `Code bloqué encore ${Math.ceil((r.secondes || 60) / 60)} min.`,
  appareil_bloque: (r) => `Appareil bloqué encore ${Math.ceil((r.secondes || 60) / 60)} min.`,
};

class CodePinModal {
  constructor(card) {
    this.card = card;
    this.host = document.createElement("div");
    this.root = this.host.attachShadow({ mode: "open" });
    this.flow = null;
    this._key = (e) => this._onKey(e);
  }

  open(flow) {
    this.flow = { buffer: "", msg: "", msgKind: "", ...flow };
    if (!this.host.isConnected) document.body.appendChild(this.host);
    document.addEventListener("keydown", this._key, true);
    this._render();
    this._touch();
  }

  close() {
    clearTimeout(this._idle);
    const f = this.flow;
    if (f) f.buffer = "";
    this.flow = null;
    if (f && f.onClose) { try { f.onClose(f.step === "fait" && f.reussi !== false); } catch (e) { /* rien */ } }
    document.removeEventListener("keydown", this._key, true);
    this.host.remove();
    this.card._focusBack();
  }

  _touch() {
    clearTimeout(this._idle);
    if (this.flow && this.flow.sansDelai) return;
    this._idle = setTimeout(() => this.close(), IDLE_MS);
  }

  _onKey(e) {
    if (!this.flow) return;
    const f = this.flow;
    if (e.key === "Escape") { e.stopPropagation(); this.close(); return; }
    if (f.step === "fait" || f.step === "personne") return;
    if (/^[0-9]$/.test(e.key)) { e.preventDefault(); e.stopPropagation(); this._digit(e.key); }
    else if (e.key === "Backspace") { e.preventDefault(); e.stopPropagation(); this._back(); }
    else if (e.key === "Enter") { e.preventDefault(); e.stopPropagation(); this._submit(); }
  }

  _digit(d) {
    const f = this.flow;
    if (f.busy || f.buffer.length >= this.card.info.pin_max) return;
    f.buffer += d; f.msg = ""; this._touch(); this._render();
  }

  _back() { const f = this.flow; if (f.busy) return; f.buffer = f.buffer.slice(0, -1); this._touch(); this._render(); }

  async _submit() {
    const f = this.flow;
    if (f.busy || f.buffer.length < this.card.info.pin_min) return;
    const val = f.buffer;
    f.buffer = "";
    this._touch();
    await this.card._step(f, val);
  }

  error(msg, shake = true) {
    if (!this.flow) return;
    this.flow.msg = msg; this.flow.msgKind = "e"; this.flow.busy = false;
    this._render();
    if (shake) {
      const b = this.root.querySelector(".boite");
      b?.classList.remove("secoue"); void b?.offsetWidth; b?.classList.add("secoue");
    }
  }

  done(text) {
    if (!this.flow) return;
    this.flow.step = "fait"; this.flow.msg = text; this.flow.msgKind = "o"; this.flow.busy = false;
    this._render();
    clearTimeout(this._idle);
    // le temps de lire : plus long pour un message de clavier (6 s au plus)
    this._idle = setTimeout(() => this.close(), Math.min(6000, Math.max(1400, String(text || "").length * 40)));
  }

  _render() {
    const f = this.flow;
    if (!f) return;
    const info = this.card.info;
    let body = "";
    if (f.step === "personne") {
      const ppl = info.personnes.filter((p) => p.a_un_code);
      body = ppl.length ? `<div class="pers">${ppl.map((p) => `
          <button data-p="${esc(p.cle)}" aria-label="${esc(p.nom)}">
            <div class="av">${p.visiteur ? "🔑" : p.photo ? `<img src="${esc(p.photo)}" alt="">` : esc((p.nom || "?").slice(0, 1).toUpperCase())}</div>
            ${esc(p.nom)}${p.bloque ? `<div class="msg e">bloqué</div>` : ""}
          </button>`).join("")}</div>`
        : `<p class="msg e">Personne n'a encore de code. Chacun le définit depuis son propre téléphone (« Mon code »).</p>`;
    } else if (f.step === "fait") {
      body = `<div class="fait" aria-hidden="true">✓</div>`;
    } else {
      const n = f.buffer.length;
      const dots = Array.from({ length: Math.max(info.pin_min, n) }, (_, i) => `<span class="${i < n ? "r" : ""}"></span>`).join("");
      body = `<div class="points" aria-label="${n} chiffre${n > 1 ? "s" : ""} saisi${n > 1 ? "s" : ""}">${dots}</div>
        <div class="clav">${["1", "2", "3", "4", "5", "6", "7", "8", "9"].map((d) => `<button data-d="${d}">${d}</button>`).join("")}
          <button data-k="back" aria-label="Effacer">⌫</button><button data-d="0">0</button>
          <button data-k="ok" class="v" aria-label="Valider" ${n < info.pin_min || f.busy ? "disabled" : ""}>✓</button></div>`;
    }
    this.root.innerHTML = `<style>${MODAL_CSS}</style>
      <div class="fond" part="fond"><div class="boite" role="dialog" aria-modal="true" aria-labelledby="t">
        <h2 id="t">${esc(f.title)}</h2>
        <div class="sous">${esc(this._subtitle())}</div>
        ${f.intro && f.step !== "fait" ? `<p class="intro">${esc(f.intro)}</p>` : ""}
        <p class="msg ${f.msgKind}" role="status" aria-live="assertive">${esc(f.msg || "")}</p>
        ${body}
        <div class="pied">${f.step !== "fait" ? `<button data-k="annuler">${esc(f.annuler || "Annuler")}</button>` : "<span></span>"}
          ${f.step === "code" && f.canChangePerson ? `<button data-k="changer">Changer de personne</button>` : ""}</div>
      </div></div>`;
    const R = this.root;
    R.querySelector(".fond").addEventListener("click", (e) => { if (e.target.classList.contains("fond")) this.close(); });
    R.querySelectorAll("[data-d]").forEach((b) => b.addEventListener("click", () => this._digit(b.dataset.d)));
    R.querySelector('[data-k="back"]')?.addEventListener("click", () => this._back());
    R.querySelector('[data-k="ok"]')?.addEventListener("click", () => this._submit());
    R.querySelector('[data-k="annuler"]')?.addEventListener("click", () => this.close());
    R.querySelector('[data-k="changer"]')?.addEventListener("click", () => { f.step = "personne"; f.personne = null; f.msg = ""; this._touch(); this._render(); });
    R.querySelectorAll("[data-p]").forEach((b) => b.addEventListener("click", () => {
      f.personne = b.dataset.p; f.step = "code"; f.msg = ""; f.canChangePerson = true; this._touch(); this._render();
    }));
    (R.querySelector("[data-p]") || R.querySelector('[data-d="1"]') || R.querySelector('[data-k="annuler"]'))?.focus();
  }

  _subtitle() {
    const f = this.flow;
    const info = this.card.info;
    if (f.step === "personne") return "Qui êtes-vous ?";
    if (f.step === "fait") return "C'est fait";
    const p = info.personnes.find((x) => x.cle === f.personne);
    const who = p ? `${p.nom} — ` : "";
    return who + ({ code: "votre code", ancien: "code actuel", nouveau: `nouveau code (${info.pin_min} à ${info.pin_max} chiffres)`,
      confirmer: "retapez le nouveau code", code_admin: "votre code d'administrateur" }[f.step] || "");
  }
}

class CodePinCard extends HTMLElement {
  setConfig(config) {
    if (config.entities && !Array.isArray(config.entities)) throw new Error("entities : liste d'entités");
    this.config = { mon_code: true, gestion: false, journal: false, ...config };
    this.ents = (config.entities || []).map((e) => (typeof e === "string" ? { entity: e } : e)).filter((e) => e && e.entity);
    this.info = null;
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    this._render();
  }

  getCardSize() { return 2 + this.ents.length; }

  static getStubConfig() { return { title: "Accès protégés", entities: [] }; }

  set hass(h) {
    const first = !this._hass;
    this._hass = h;
    if (first || (h.user && this._uid !== h.user.id)) { this._uid = h.user?.id; this._load(); return; }
    const sig = this.ents.map((e) => { const s = h.states[e.entity]; return s ? s.state + s.last_updated : "-"; }).join("|");
    if (sig !== this._sig) { this._sig = sig; this._render(); }
  }

  connectedCallback() {
    this._timer = setInterval(() => this._load(), 60000);
    this._maj = () => this._load();
    window.addEventListener("code-pin-maj", this._maj);  // code enregistré depuis la fenêtre d'invitation
  }

  disconnectedCallback() {
    clearInterval(this._timer);
    window.removeEventListener("code-pin-maj", this._maj);
    this.modal?.close();
  }

  async _ws(msg) { return this._hass.callWS(msg); }

  async _load() {
    if (!this._hass) return;
    try {
      this.info = await this._ws({ type: "code_pin/info", entites: this.ents.map((e) => e.entity) });
      this._err = null;
      if (this.config.journal && this.info.moi.admin) {
        const j = await this._ws({ type: "code_pin/journal", jours: 30, limite: 40 });
        this._journal = j.entrees || [];
      }
    } catch (e) {
      this._err = e?.code === "unknown_command" ? "Module « Codes d'accès » non installé." : (e?.message || String(e));
    }
    this._render();
  }

  _toast(text, kind = "") {
    this._msg = { text, kind };
    this._render();
    clearTimeout(this._toastT);
    this._toastT = setTimeout(() => { this._msg = null; this._render(); }, 6000);
  }

  _focusBack() { this._lastBtn?.focus?.(); }

  _render() {
    const R = this.shadowRoot;
    if (!R || !this.config) return;
    const info = this.info;
    const h = this._hass;
    let html = `<style>${CSS}</style><ha-card>`;
    html += `<div class="titre"><span>🔐 ${esc(this.config.title || "Accès protégés")}</span>${info && info.moi.admin ? `<span class="mode">${info.mode === "blocage" ? "blocage" : "observation"}</span>` : ""}</div>`;
    if (this._err) html += `<p class="note err">${esc(this._err)}</p>`;
    else if (!info || !h) html += `<p class="note">Chargement…</p>`;
    else {
      html += this._actionsHtml(info, h) + this._monCodeHtml(info) + this._gestionHtml(info) + this._journalHtml(info);
    }
    if (this._msg) html += `<div class="toast ${this._msg.kind}" role="status">${esc(this._msg.text)}</div>`;
    html += `</ha-card>`;
    R.innerHTML = html;
    R.querySelectorAll("ha-state-icon[data-ent]").forEach((el) => {
      const st = h?.states[el.dataset.ent];
      if (st) { el.hass = h; el.stateObj = st; }
    });
    R.querySelectorAll("[data-act]").forEach((b) => b.addEventListener("click", () => {
      this._lastBtn = b; this._startAction(b.dataset.ent, b.dataset.act);
    }));
    R.querySelectorAll("[data-g]").forEach((b) => b.addEventListener("click", () => { this._lastBtn = b; this._startGestion(b.dataset.g, b.dataset.p); }));
  }

  _actionsHtml(info, h) {
    if (!this.ents.length) return "";
    const rows = this.ents.map((c) => {
      const st = h.states[c.entity];
      const d = info.entites[c.entity];
      const name = c.name || st?.attributes?.friendly_name || c.entity;
      if (!st) return `<div class="ligne"><div class="nom"><b>${esc(name)}</b><small class="err">introuvable</small></div></div>`;
      const etat = h.formatEntityState ? h.formatEntityState(st) : st.state;
      const cls = `c-${ETAT_CLASSE(st)}`;
      const ico = `<div class="ico ${cls}" aria-hidden="true"><ha-state-icon data-ent="${esc(c.entity)}"></ha-state-icon></div>`;
      const etatHtml = `<span class="etat ${cls}">${esc(etat)}</span><span class="depuis">${esc(DEPUIS(st.last_changed))}</span>`;
      if (!d?.protege) {
        return `<div class="ligne">${ico}<div class="nom"><b>${esc(name)}</b>${etatHtml}<br><small class="warn">${info.moi.admin ? "non protégé : ajouter l'étiquette « Protégé par code »" : "non protégé"}</small></div></div>`;
      }
      const btns = d.actions.map((a) => `<button class="b ${a.code ? "p" : ""}" data-ent="${esc(c.entity)}" data-act="${esc(a.cle)}"
          aria-label="${esc(a.libelle)} ${esc(name)}${a.code ? " (code demandé)" : ""}">${a.code ? "🔒 " : ""}${esc(a.libelle)}</button>`).join("");
      return `<div class="ligne">${ico}<div class="nom"><b>${esc(name)}</b>${etatHtml}${d.distant ? `<br><small>via l'autre maison</small>` : ""}</div><div class="btns">${btns}</div></div>`;
    }).join("");
    return `<div>${rows}</div>`;
  }

  _monCodeHtml(info) {
    if (!this.config.mon_code) return "";
    const m = info.moi;
    let inner;
    if (m.type === "personne") {
      inner = `<div class="ligne"><div class="nom"><b>${esc(m.nom)}</b><small class="${m.a_un_code ? "ok" : "warn"}">${m.a_un_code ? "code défini" : "pas encore de code"}</small></div>
        <div class="btns"><button class="b p" data-g="mon_code">${m.a_un_code ? "Changer mon code" : "Définir mon code"}</button></div></div>${this._clavierHtml(m)}`;
    } else if (m.type === "tablette") {
      inner = `<p class="note">Tablette « ${esc(m.appareil)} » : chacun choisit sa photo puis tape son code. Pour créer ou changer son code, utiliser son propre téléphone.</p>`;
    } else {
      inner = `<p class="note">Ce compte n'est relié à aucune personne : les actions protégées sont impossibles ici.</p>`;
    }
    return `<div class="sec"><h3>Mon code</h3>${inner}</div>`;
  }

  _clavierHtml(m) {
    const c = m.clavier;
    if (!c || !m.a_un_code) return "";
    const CL = { actif: "ok", a_faire: "warn", refuse: "err", erreur: "warn", inactif: "", sans_code: "warn" };
    const TXT = { actif: "actif", a_faire: "à activer", refuse: "refusé", erreur: "en attente", inactif: "pas de clavier", sans_code: "pas encore de code" };
    const lieux = (c.lieux && c.lieux.length) ? c.lieux : [{ lieu: c.lieu || "Portail", etat: c.etat, ici: true }];
    const aFaire = lieux.filter((x) => ["a_faire", "erreur"].includes(x.etat));
    const bouton = aFaire.length
      ? `<div class="btns"><button class="b p" data-g="clavier">Enregistrer au clavier</button></div>` : "";
    const ici = lieux.find((x) => x.ici);
    const aide = aFaire.length
      ? `Tapez votre code une fois ici pour que ${aFaire.length > 1 ? "les claviers l'enregistrent" : "le clavier l'enregistre"} (rien ne s'ouvre).`
      : (ici && ici.etat === "actif") ? `Ce code sert aussi ${lieux.length > 1 ? "aux claviers" : "au clavier"}${c.horaires ? ", pendant vos horaires" : ""}.`
        : (c.message || "");
    const etats = lieux.filter((x) => x.etat !== "autre").map((x) =>
      `<small class="${CL[x.etat] ?? ""}">${esc(guill(x.lieu))} : ${esc(TXT[x.etat] || x.etat)}</small>`).join(" · ");
    const titre = lieux.length > 1 ? "Claviers" : `Clavier ${esc(guill(lieux[0].lieu))}`;
    return `<div class="ligne"><div class="nom"><b>${titre}</b>${lieux.length > 1 ? `<br>${etats}` : `<small class="${CL[lieux[0].etat] ?? ""}">${esc(TXT[lieux[0].etat] || c.libelle)}</small>`}
      ${aide ? `<br><small>${esc(aide)}</small>` : ""}${ici && ici.etat === "refuse" && c.message ? `<br><small>${esc(c.message)}</small>` : ""}</div>${bouton}</div>`;
  }

  _gestionHtml(info) {
    if (!this.config.gestion || !info.moi.admin) return "";
    const rows = info.personnes.map((p) => `<div class="ligne"><div class="nom"><b>${esc(p.nom)}</b>
        <small class="${p.a_un_code ? "ok" : "warn"}">${p.a_un_code ? "code défini" : "pas de code"}${p.bloque ? ` · <span class="err">bloqué ${Math.ceil(p.bloque / 60)} min</span>` : ""}</small></div>
        <div class="btns">${!p.moi ? `<button class="b" data-g="definir" data-p="${esc(p.cle)}">Définir</button>` : ""}
        ${p.a_un_code ? `<button class="b d" data-g="effacer" data-p="${esc(p.cle)}">Effacer</button>` : ""}
        ${p.bloque ? `<button class="b" data-g="debloquer" data-p="${esc(p.cle)}">Débloquer</button>` : ""}</div></div>`).join("");
    const sync = Object.entries(info.synchro || {}).map(([k, v]) => `<div class="note ${v.ok ? "ok" : "err"}">${esc(k)} : ${v.ok ? "codes synchronisés" : esc(v.erreur || "erreur")}
        (${new Date(v.t * 1000).toLocaleTimeString()})</div>`).join("") || `<p class="note">Aucun autre Home Assistant relié.</p>`;
    return `<div class="sec"><h3>Codes de la famille</h3>${rows}
      <h3 style="margin-top:10px">Autre Home Assistant</h3>${sync}<button class="b" data-g="synchro">Synchroniser maintenant</button>
      <p class="note">Entités protégées ici : ${(info.protegees || []).length}. Pour en ajouter : appareil → ⚙️ → Étiquettes → « Protégé par code ».</p></div>`;
  }

  _journalHtml(info) {
    if (!this.config.journal || !info.moi.admin) return "";
    const RES = { ok: "✅", refuse: "❌ code faux", bloque: "🔒 bloqué", erreur: "⚠️ erreur", commande_directe: "⚠️ sans code" };
    const rows = (this._journal || []).map((e) => `<tr><td>${esc(new Date(e.t * 1000).toLocaleString([], { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }))}</td>
        <td>${esc(e.personne)}${e.appareil ? `<br><small>tablette ${esc(e.appareil)}</small>` : ""}${e.site ? `<br><small>${esc(e.site)}</small>` : ""}</td>
        <td>${esc(e.nom_entite || e.entite || "")} <small>${esc(e.action)}</small></td>
        <td>${esc(RES[e.resultat] || e.resultat)}<span class="opt">${e.detail ? `<br><small>${esc(e.detail)}</small>` : ""}</span></td></tr>`).join("");
    return `<div class="sec"><h3>Journal (30 jours)</h3>${rows ? `<table><thead><tr><th>Quand</th><th>Qui</th><th>Quoi</th><th>Résultat</th></tr></thead><tbody>${rows}</tbody></table>` : `<p class="note">Rien pour l'instant.</p>`}</div>`;
  }

  // ───────── déroulés ─────────
  _modal() { if (!this.modal) this.modal = new CodePinModal(this); return this.modal; }

  async _startAction(entity, act) {
    const d = this.info.entites[entity];
    const a = d?.actions.find((x) => x.cle === act);
    if (!a) return;
    const st = this._hass.states[entity];
    const name = this.ents.find((e) => e.entity === entity)?.name || st?.attributes?.friendly_name || entity;
    if (!a.code) { this._exec({ kind: "action", entity, act, title: `${a.libelle} — ${name}` }, null); return; }
    const m = this.info.moi;
    if (m.type === "aucun") { this._toast("Ce compte n'est relié à aucune personne : action impossible ici.", "err"); return; }
    if (m.type === "personne" && !m.a_un_code) { this._toast("Définissez d'abord votre code (« Mon code »).", "warn"); return; }
    const tablet = m.type === "tablette";
    if (tablet) { try { await this._load(); } catch (e) { /* liste d'avant gardée */ } } // codes visiteur à jour
    this._modal().open({ kind: "action", entity, act, title: `${a.libelle} — ${name}`, step: tablet ? "personne" : "code",
      personne: tablet ? null : m.cle });
  }

  _startGestion(what, cle) {
    const m = this.info.moi;
    if (what === "synchro") { this._sync(); return; }
    if (what === "clavier") {
      this._modal().open({ kind: "clavier", title: titreClavier(m.clavier), step: "code", personne: m.cle,
        intro: RAPPEL_TEXTES.retaper(m.clavier) });
      return;
    }
    if (what === "mon_code") {
      this._modal().open({ kind: "mon_code", title: m.a_un_code ? "Changer mon code" : "Définir mon code",
        step: m.a_un_code ? "ancien" : "nouveau", personne: m.cle });
      return;
    }
    if (!m.a_un_code) { this._toast("Définissez d'abord votre propre code.", "warn"); return; }
    const p = this.info.personnes.find((x) => x.cle === cle);
    const titles = { definir: `Code de ${p?.nom}`, effacer: `Effacer le code de ${p?.nom}`, debloquer: `Débloquer ${p?.nom}` };
    this._modal().open({ kind: what, cible: cle, title: titles[what], step: "code_admin", personne: m.cle });
  }

  async _sync() {
    try { await this._ws({ type: "code_pin/synchroniser" }); this._toast("Synchronisation faite."); }
    catch (e) { this._toast(e.message || "Erreur", "err"); }
    this._load();
  }

  async _step(f, val) {
    const M = this.modal;
    if (f.kind === "action") { await this._exec(f, val); return; }
    if (f.kind === "clavier") {
      f.busy = true; M._render();
      const r = await this._call({ type: "code_pin/clavier_activer", code: val });
      if (r.ok) {
        const res = resultatsClavier(r);
        f.reussi = res.length > 0 && res.every((x) => ["actif", "en_cours"].includes(x.etat));
        M.done(f.reussi ? `${texteResultats(res)} Rien ne s'est ouvert : tapez ce code sur le clavier, devant la porte.`
          : texteResultats(res));
        this._load();
      } else M.error(this._errText(r));
      return;
    }
    if (f.step === "ancien") { f.ancien = val; f.step = "nouveau"; M._render(); return; }
    if (f.step === "code_admin") {
      f.code_admin = val;
      if (f.kind === "definir") { f.step = "nouveau"; f.personne = f.cible; M._render(); return; }
      f.busy = true; M._render();
      const r = await this._call({ type: `code_pin/${f.kind}`, personne: f.cible, code_admin: val });
      if (r.ok) { M.done(f.kind === "effacer" ? "Code effacé" : "Débloqué"); this._load(); }
      else M.error(this._errText(r));
      return;
    }
    if (f.step === "nouveau") { f.nouveau = val; f.step = "confirmer"; M._render(); return; }
    if (f.step === "confirmer") {
      if (val !== f.nouveau) { f.nouveau = ""; f.step = "nouveau"; M.error("Les deux codes sont différents : recommencez."); return; }
      f.busy = true; M._render();
      const msg = { type: "code_pin/definir", nouveau: f.nouveau };
      if (f.kind === "mon_code" && f.ancien) msg.ancien = f.ancien;
      if (f.kind === "definir") { msg.personne = f.cible; msg.code_admin = f.code_admin; }
      const r = await this._call(msg);
      f.nouveau = ""; f.ancien = ""; f.code_admin = "";
      if (r.ok) {
        const res = resultatsClavier(r);
        if (res.length) f.reussi = res.every((x) => ["actif", "en_cours", "inactif"].includes(x.etat));
        M.done(res.length ? `Code enregistré. ${texteResultats(res)}` : "Code enregistré");
        this._load(); return;
      }
      // code faux (ancien / administrateur) : on reprend depuis le début
      f.step = f.kind === "mon_code" ? (this.info.moi.a_un_code ? "ancien" : "nouveau") : "code_admin";
      if (f.kind === "definir") f.personne = this.info.moi.cle;
      M.error(this._errText(r));
    }
  }

  async _exec(f, code) {
    const M = this.modal;
    if (M && M.flow) { f.busy = true; M._render(); }
    const msg = { type: "code_pin/executer", entity_id: f.entity, action: f.act };
    if (code) msg.code = code;
    if (code && f.personne) msg.personne = f.personne;
    const r = await this._call(msg);
    if (r.ok) {
      if (M && M.flow) M.done(r.qui ? `Fait — ${r.qui}` : "Fait");
      else this._toast(`${f.title} : fait.`, "ok");
      return;
    }
    if (M && M.flow) {
      M.error(this._errText(r));
      if (r.erreur === "bloque" || r.erreur === "appareil_bloque") this._load();
    } else this._toast(this._errText(r), "err");
  }

  async _call(msg) {
    try { return await this._ws(msg); }
    catch (e) { return { ok: false, erreur: "ws", message: e?.message || "Erreur de connexion" }; }
  }

  _errText(r) { return (ERREURS[r.erreur] ? ERREURS[r.erreur](r) : r.message) || "Erreur"; }
}

if (!customElements.get("code-pin-card")) {
  customElements.define("code-pin-card", CodePinCard);
  window.customCards = window.customCards || [];
  window.customCards.push({ type: "code-pin-card", name: "Codes d'accès", description: "Actions protégées par un code personnel" });
  console.info(`%c code-pin-card ${VERSION} `, "background:#c62828;color:#fff;border-radius:3px");
}

// ───────── résultats des claviers (ce site et les autres) ─────────
const TXT_CLAVIER = { actif: "enregistré", en_cours: "en cours d'envoi", refuse: "refusé", erreur: "pas joignable pour l'instant",
  inactif: "pas de droit à ce clavier", code_different: "pas encore à jour, il sera demandé une fois", inconnu: "personne inconnue là-bas",
  a_faire: "à faire", absent: "pas de clavier" };
function resultatsClavier(r) {
  const out = [];
  if (r.clavier) out.push({ lieu: r.clavier.lieu || "Portail", etat: r.clavier.etat, message: r.clavier.message || "" });
  for (const a of (r.autres_claviers || [])) out.push({ lieu: a.lieu || a.site || "Autre site", etat: a.etat, message: a.message || "" });
  return out.filter((x) => x.etat !== "absent");
}
const guill = (l) => `« ${l} »`;
const listeLieux = (l) => l.length > 1 ? `${l.slice(0, -1).map(guill).join(", ")} et ${guill(l[l.length - 1])}` : guill(l[0]);
function texteResultats(res) {
  const ok = res.filter((x) => x.etat === "actif").map((x) => x.lieu);
  const out = ok.length ? [`Code enregistré ${ok.length > 1 ? "aux claviers" : "au clavier"} ${listeLieux(ok)}.`] : [];
  for (const x of res.filter((y) => y.etat !== "actif")) {
    out.push(`Clavier ${guill(x.lieu)} : ${TXT_CLAVIER[x.etat] || x.etat}${["refuse", "erreur"].includes(x.etat) && x.message ? ` (${x.message})` : ""}.`);
  }
  return out.join(" ");
}
function titreClavier(c) {
  const l = ((c && c.lieux) || []).filter((x) => ["a_faire", "erreur"].includes(x.etat)).map((x) => x.lieu);
  if (l.length > 1) return "Enregistrer votre code aux claviers";
  const lieu = l[0] || (c && c.lieu);
  return lieu ? `Enregistrer votre code au clavier ${guill(lieu)}` : "Enregistrer votre code au clavier";
}

// ───────── invitation au clavier du portail ─────────
// Une seule par page : vérifie à l'ouverture, puis au retour sur l'appli (au plus toutes les 30 min).
const RAPPEL_REPORT_MS = 24 * 3600 * 1000;
const RAPPEL_ECART_MS = 30 * 60 * 1000;
const RAPPEL_TEXTES = {
  retaper: (c) => {
    const l = ((c && c.lieux) || []).filter((x) => x.etat === "a_faire").map((x) => x.lieu);
    const qui = l.length > 1 ? `Les claviers ${listeLieux(l)} ne connaissent` : `Le clavier ${l[0] ? guill(l[0]) : "du portail"} ne connaît`;
    return `${qui} pas encore votre code. Tapez-le une fois ici pour ${l.length > 1 ? "qu'ils l'enregistrent" : "qu'il l'enregistre"}. `
      + "Rien ne s'ouvre maintenant : ensuite, vous taperez ce code sur le clavier, devant la porte.";
  },
};

const rappelCle = (uid) => `code_pin.rappel_clavier.${uid}`;
const lireReport = (uid) => { try { return Number(localStorage.getItem(rappelCle(uid)) || 0); } catch (e) { return 0; } };
const noterReport = (uid, t) => { try { localStorage.setItem(rappelCle(uid), String(t)); } catch (e) { /* navigation privée */ } };

async function attendreHass(maxMs = 120000) {
  const debut = Date.now();
  while (Date.now() - debut < maxMs) {
    const h = document.querySelector("home-assistant")?.hass;
    if (h && h.user && h.connection) return h;
    await new Promise((r) => setTimeout(r, 1000));
  }
  return null;
}

const codePinRappel = {
  ouvert: false,
  derniere: 0,
  async verifier(force = false) {
    if (this.ouvert || document.hidden) return;
    const maint = Date.now();
    if (!force && maint - this.derniere < RAPPEL_ECART_MS) return;
    this.derniere = maint;
    const hass = await attendreHass();
    if (!hass || this.ouvert) return;
    const uid = hass.user.id;
    if (lireReport(uid) > Date.now()) return;
    let info;
    try { info = await hass.callWS({ type: "code_pin/info", entites: [] }); } catch (e) { return; }
    const m = info && info.moi;
    const quoi = m && m.type === "personne" && m.a_un_code && m.clavier && m.clavier.rappel;
    if (!quoi || this.ouvert || lireReport(uid) > Date.now()) return;
    this.ouvrir(hass, info, quoi);
  },
  ouvrir(hass, info, quoi) {
    const card = document.createElement("code-pin-card");
    card.setConfig({ mon_code: true, entities: [] });
    card._hass = hass;
    card.info = info;
    const m = info.moi;
    const fin = (reussi) => {
      this.ouvert = false;
      if (!reussi) noterReport(hass.user.id, Date.now() + RAPPEL_REPORT_MS);
      window.dispatchEvent(new Event("code-pin-maj"));
    };
    this.ouvert = true;
    const commun = { personne: m.cle, annuler: "Plus tard", sansDelai: true, onClose: fin };
    if (quoi === "changer") {
      card._modal().open({ ...commun, kind: "mon_code", title: `Clavier ${m.clavier.lieu ? guill(m.clavier.lieu) : "du portail"} : changer de code`, step: "ancien",
        intro: `${m.clavier.message || "Votre code ne peut pas servir à ce clavier."} `
          + "Le nouveau code servira partout (écrans et clavier). Rien ne s'ouvre maintenant." });
    } else {
      card._modal().open({ ...commun, kind: "clavier", title: titreClavier(m.clavier), step: "code",
        intro: RAPPEL_TEXTES.retaper(m.clavier) });
    }
  },
};

if (!window.__codePinRappel) {
  window.__codePinRappel = codePinRappel;
  setTimeout(() => codePinRappel.verifier(true), 4000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) codePinRappel.verifier(); });
}

// ───────── comptes UniFi à relier (tableau Admin) ─────────
// Lit l'attribut « a_relier » du capteur de diagnostic du clavier. Aucune action à l'affichage : l'action
// code_pin.relier_compte n'est appelée qu'après un clic sur « Relier » puis sur « Oui, relier ».
class CodePinComptesCard extends HTMLElement {
  setConfig(config) {
    this.config = { title: "Comptes UniFi à relier", ...config };
    this._confirm = null;
    this._msg = null;
    this._enCours = false;
    this._saisie = this._saisie || {};   // adresse et nom tapés, par personne : jamais remis à zéro par un redessin
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    this._render();
  }

  getCardSize() { return 3; }

  static getStubConfig() { return {}; }

  set hass(h) {
    this._hass = h;
    const st = this._capteur();
    const sig = JSON.stringify([st && st.attributes.a_relier, st && st.attributes.console, h.user && h.user.is_admin,
      st && invitationsARenvoyer(st.attributes)]);
    if (sig !== this._sig) {
      this._sig = sig;
      // une case en cours de saisie n'est jamais redessinée sous les doigts : le redessin attend qu'on la quitte
      if (this._saisieActive()) this._attente = true;
      else this._render();
    }
  }

  _saisieActive() {
    const a = this.shadowRoot && this.shadowRoot.activeElement;
    return !!(a && a.tagName === "INPUT");
  }

  _capteur() {
    const h = this._hass;
    if (!h) return null;
    if (this.config && this.config.entity) return h.states[this.config.entity] || null;
    return Object.values(h.states).find((s) => s.entity_id.startsWith("sensor.")
      && s.attributes && Array.isArray(s.attributes.a_relier) && "objets_ha" in s.attributes) || null;
  }

  _render() {
    const R = this.shadowRoot;
    if (!R || !this.config) return;
    const h = this._hass;
    const st = this._capteur();
    let corps;
    if (!h) corps = "";
    else if (!(h.user && h.user.is_admin)) corps = `<p class="note">Réservé aux administrateurs.</p>`;
    else if (!st) corps = `<p class="note">Clavier UniFi Access non réglé (ou module Codes d'accès 1.5.0 pas encore installé).</p>`;
    else corps = this._listeHtml(st);
    R.innerHTML = `<style>${CSS_COMPTES}</style><ha-card>
      <div class="titre">${esc(this.config.title)}</div>${this._msg ? `<div class="msg ${this._msg.ok ? "ok" : "err"}">${esc(this._msg.texte)}</div>` : ""}
      <div class="corps">${corps}</div></ha-card>`;
    R.querySelectorAll("[data-relier]").forEach((b) => b.addEventListener("click", () => {
      this._confirm = { personne: b.dataset.personne, compte: b.dataset.relier, nomP: b.dataset.nomp, nomC: b.dataset.nomc };
      this._msg = null; this._render();
    }));
    R.querySelectorAll("[data-renvoyer]").forEach((b) => b.addEventListener("click", () => this._renvoyer(b.dataset.renvoyer, b.dataset.nomp)));
    R.querySelector('[data-k="non"]')?.addEventListener("click", () => { this._confirm = null; this._render(); });
    R.querySelector('[data-k="oui"]')?.addEventListener("click", () => this._relier());
    R.querySelectorAll("input[data-champ]").forEach((i) => {
      i.addEventListener("input", () => {
        const s = (this._saisie[i.dataset.personne] = this._saisie[i.dataset.personne] || { email: "", nom: "" });
        s[i.dataset.champ] = i.value;
        const b = [...R.querySelectorAll("button[data-creer]")].find((x) => x.dataset.creer === i.dataset.personne);
        if (b) b.disabled = this._enCours || !this._pret(b.dataset.creer, b.dataset.nomp);
        const aide = [...R.querySelectorAll("[data-aide]")].find((x) => x.dataset.aide === i.dataset.personne);
        if (aide) aide.hidden = !s.email || emailValide(s.email) || i.dataset.champ !== "email";
      });
      i.addEventListener("blur", () => { setTimeout(() => { if (this._attente && !this._saisieActive()) { this._attente = false; this._render(); } }, 0); });
    });
    R.querySelectorAll("button[data-creer]").forEach((b) => b.addEventListener("click", () => {
      const s = this._saisie[b.dataset.creer] || {};
      if (this._enCours || !this._pret(b.dataset.creer, b.dataset.nomp)) return;
      this._confirm = { personne: b.dataset.creer, compte: "__email__", nomP: b.dataset.nomp, email: s.email.trim(), nom: (s.nom || "").trim() };
      this._msg = null; this._render();
    }));
  }

  // adresse valide, et nom de famille saisi quand la personne n'a qu'un prénom (UniFi l'exige, 1.5.2)
  _pret(cle, nomP) {
    const s = this._saisie[cle] || {};
    const seulPrenom = !String(nomP || "").trim().includes(" ");
    return emailValide(s.email) && (!seulPrenom || nomFamilleValide(s.nom));
  }

  _formCreer(p) {
    const s = this._saisie[p.cle] || { email: "", nom: "" };
    const id = `cp-${String(p.cle).replace(/[^a-z0-9_]/gi, "")}`;
    const seulPrenom = !String(p.nom || "").trim().includes(" ");
    const enConf = this._confirm && this._confirm.personne === p.cle && this._confirm.compte === "__email__";
    const prenom = String(p.nom || "").split(" ")[0];
    return `<div class="form">
      <label for="${id}-e">Adresse e-mail de ${esc(prenom)}</label>
      <input id="${id}-e" type="email" inputmode="email" autocomplete="off" spellcheck="false" maxlength="254"
        data-champ="email" data-personne="${esc(p.cle)}" value="${esc(s.email)}" ${this._enCours || enConf ? "disabled" : ""}>
      <small class="aide err" data-aide="${esc(p.cle)}" ${!s.email || emailValide(s.email) ? "hidden" : ""}>Adresse incomplète ou mal écrite.</small>
      ${seulPrenom ? `<label for="${id}-n">Nom de famille de ${esc(prenom)} <small>(demandé par UniFi)</small></label>
      <input id="${id}-n" type="text" autocomplete="off" maxlength="40" data-champ="nom" data-personne="${esc(p.cle)}" value="${esc(s.nom)}" ${this._enCours || enConf ? "disabled" : ""}>` : ""}
      ${enConf ? "" : `<button class="b p" data-creer="${esc(p.cle)}" data-nomp="${esc(p.nom)}" ${this._enCours || !this._pret(p.cle, p.nom) ? "disabled" : ""}>Créer son compte UniFi</button>`}
      </div>${enConf ? this._confirmHtml() : ""}`;
  }

  _listeHtml(st) {
    const a = st.attributes;
    if (a.console && a.console !== "joignable") return `<p class="note">Console UniFi Access : ${esc(a.console)}.</p>`;
    if (!a.comptes_lus) return `<p class="note">Comptes UniFi pas encore lus : revenir dans quelques minutes.</p>`;
    const liste = a.a_relier || [];
    const inv = invitationsARenvoyer(a);
    const blocInv = inv.length ? `<div class="pers inv"><div class="nom">Invitations UniFi en attente</div>
      ${inv.map((x) => `<div class="cand"><div>✉️ <b>${esc(x.nom)}</b> : ${esc(texteInvitation(x))}${x.nomUnifi ? `<br><small>Nom dans UniFi : « ${esc(x.nomUnifi)} »</small>` : ""}</div>
        <button class="b p" data-renvoyer="${esc(x.cle)}" data-nomp="${esc(x.nom)}" ${this._enCours ? "disabled" : ""}>${this._enCours === x.cle ? "…" : "Renvoyer l'invitation"}</button></div>`).join("")}
      <p class="note">La personne accepte l'invitation reçue par e-mail (expéditeur Ubiquiti / UI.com, regarder aussi les indésirables), puis tape son code une fois sur un écran d'ici : la ligne disparaît toute seule. Dans la console, un compte en attente se trouve dans <b>Personnes</b>, filtre <b>« Invitation en attente »</b> (il n'apparaît pas dans l'appli Access avant).</p></div>` : "";
    if (!liste.length) return `${blocInv}<p class="note ok">✓ Chaque personne qui a un code a un compte UniFi qui marche.</p>`;
    const c = this._confirm;
    return blocInv + liste.map((p) => {
      if (p.creation) {
        const xi = inv.find((x) => x.cle === p.cle);
        const suite = p.compte_cree ? (xi && xi.statut !== "envoyee"
          ? `Compte UniFi créé, mais aucun e-mail n'est parti : renvoyer l'invitation ci-dessus.`
          : `Compte UniFi créé, invitation envoyée : ${p.nom} accepte l'invitation reçue par e-mail, puis tape son code une fois sur un écran d'ici.`)
          : !p.adresse_reglee ? `Indiquez l'adresse e-mail de ${p.nom} dans Paramètres › Codes d'accès › Configurer (« Adresses e-mail pour UniFi ») : sans adresse, aucun compte n'est créé.`
          : `Création du compte UniFi en cours.`;
        return `<div class="pers"><div class="nom">${esc(p.nom)} <small>${p.compte_cree ? "Compte UniFi créé par Home Assistant" : "Compte UniFi à créer"}</small></div>
          <p class="note">${esc(p.message && (p.etat === "refuse" || !p.compte_cree) ? p.message : suite)}</p>${detailTechnique(a, p.cle)}
          ${this._btnVisiteur(p)}</div>`;
      }
      const cands = (p.candidats || []).map((x) => {
        const indic = [`adresse : ${x.adresse ? "oui" : "non"}`, `code : ${x.code === null || x.code === undefined ? "?" : x.code ? "oui" : "non"}`,
          x.statut, x.cree_par_ha ? "créé par Home Assistant" : "", x.actuel ? "compte actuel" : ""].filter(Boolean).join(" · ");
        const choisi = c && c.personne === p.cle && c.compte === x.id;
        return `<div class="cand"><div><b>${esc(x.nom)}</b><br><small>${esc(indic)}</small></div>
          ${choisi ? "" : `<button class="b p" ${this._enCours ? "disabled" : ""} data-relier="${esc(x.id)}" data-personne="${esc(p.cle)}" data-nomp="${esc(p.nom)}" data-nomc="${esc(x.nom)}">Relier</button>`}</div>
          ${choisi ? this._confirmHtml() : ""}`;
      }).join("");
      const aucun = c && c.personne === p.cle && c.compte === "__aucun__";
      const creer = c && c.personne === p.cle && c.compte === "__creer__";
      const btnCreer = creer ? "" : p.adresse_reglee
        ? `<button class="b" ${this._enCours ? "disabled" : ""} data-relier="__creer__" data-personne="${esc(p.cle)}" data-nomp="${esc(p.nom)}" data-nomc="">Créer son compte</button>`
        : this._formCreer(p);
      return `<div class="pers"><div class="nom">${esc(p.nom)} <small>${esc(p.message || "")}</small></div>
        ${detailTechnique(a, p.cle)}${cands || `<p class="note">Aucun compte UniFi ne lui ressemble : créer son compte ci-dessous, ou en choisir un dans Paramètres › Codes d'accès › Configurer.</p>`}
        <div class="cand">${aucun ? "" : `<button class="b" ${this._enCours ? "disabled" : ""} data-relier="__aucun__" data-personne="${esc(p.cle)}" data-nomp="${esc(p.nom)}" data-nomc="">Pas de clavier pour ${esc(p.nom)}</button>`}</div>
        ${aucun ? this._confirmHtml() : ""}
        ${p.adresse_reglee ? `<div class="cand">${btnCreer}</div>` : btnCreer}${creer ? this._confirmHtml() : ""}
        ${this._btnVisiteur(p)}</div>`;
    }).join("");
  }

  // 1.5.5 : « code au clavier seulement » (visiteur UniFi, sans compte ni invitation)
  _btnVisiteur(p) {
    const c = this._confirm;
    if (c && c.personne === p.cle && c.compte === "__visiteur__") return this._confirmHtml();
    return `<div class="cand"><div><small>Sans compte ni e-mail : un code au clavier, valable jusqu'à sa date de fin.</small></div>
      <button class="b" ${this._enCours ? "disabled" : ""} data-relier="__visiteur__" data-personne="${esc(p.cle)}" data-nomp="${esc(p.nom)}" data-nomc="">Code au clavier seulement</button></div>`;
  }

  _confirmHtml() {
    const c = this._confirm;
    const q = c.compte === "__email__"
      ? `Créer le compte UniFi de ${c.nomP}${c.nom ? ` ${c.nom}` : ""} avec ${c.email} ? Une invitation lui sera envoyée.`
      : c.compte === "__aucun__"
      ? `Ne pas relier ${c.nomP} à UniFi : son code ne servira pas au clavier.`
      : c.compte === "__creer__"
      ? `Créer le compte UniFi de ${c.nomP} ? UniFi lui envoie une invitation par e-mail ; ensuite ${c.nomP} tape son code une fois sur un écran d'ici.`
      : c.compte === "__visiteur__"
      ? `Code au clavier seulement pour ${c.nomP} ? Pas de compte UniFi ni d'e-mail : ${c.nomP} tape son code une fois sur un écran d'ici. Un compte UniFi créé pour ${c.nomP} par Home Assistant sera supprimé.`
      : `Relier ${c.nomP} au compte UniFi « ${c.nomC} » ? ${c.nomP} devra retaper son code une fois sur un écran (rien ne s'ouvre).`;
    return `<div class="conf"><div>${esc(q)}</div><div class="btns">
      <button class="b p" data-k="oui" ${this._enCours ? "disabled" : ""}>${this._enCours ? "…" : ["__creer__", "__email__"].includes(c.compte) ? "Oui, créer" : c.compte === "__visiteur__" ? "Oui" : "Oui, relier"}</button>
      <button class="b" data-k="non" ${this._enCours ? "disabled" : ""}>Annuler</button></div></div>`;
  }

  async _renvoyer(cle, nomP) {
    if (this._enCours) return;
    this._enCours = cle; this._msg = null; this._render();
    let r;
    try { r = await this._hass.callWS({ type: "code_pin/renvoyer_invitation", personne: cle }); }
    catch (e) { r = { ok: false, message: (e && e.message) || "Échec de connexion : rien n'est parti." }; }
    const ok = !!(r && r.ok && ["envoyee", "verifiee"].includes(r.resultat));
    this._msg = { ok, texte: (r && r.message) || (ok ? `Invitation renvoyée à ${nomP}.` : "Échec : rien n'est parti.") };
    this._enCours = false; this._render();
  }

  async _relier() {
    const c = this._confirm;
    if (!c || this._enCours) return;
    this._enCours = true; this._render();
    if (c.compte === "__email__") {
      let r;
      try { r = await this._hass.callWS({ type: "code_pin/creer_compte", personne: c.personne, email: c.email, nom: c.nom }); }
      catch (e) { r = { ok: false, message: (e && e.message) || "Échec de connexion : rien n'a été changé." }; }
      if (r && r.ok) {
        delete this._saisie[c.personne];
        this._msg = { ok: true, texte: `C'est demandé : le compte UniFi de ${c.nomP} est créé dans la minute, puis l'invitation part.` };
      } else {
        this._msg = { ok: false, texte: (r && r.message) || "Échec : rien n'a été changé." };  // la saisie reste affichée
      }
      this._enCours = false; this._confirm = null; this._render();
      return;
    }
    try {
      await this._hass.callService("code_pin", "relier_compte", { personne: c.personne, compte: c.compte });
      this._msg = { ok: true, texte: c.compte === "__aucun__" ? `C'est noté : pas de clavier pour ${c.nomP}.`
        : c.compte === "__creer__" ? `C'est demandé : le compte UniFi de ${c.nomP} est créé dans la minute, puis l'invitation part.`
        : c.compte === "__visiteur__" ? `C'est noté : ${c.nomP} tape son code une fois sur un écran d'ici, et le portail l'accepte.`
        : `C'est relié. ${c.nomP} devra retaper son code une fois sur un écran.` };
    } catch (e) {
      this._msg = { ok: false, texte: (e && e.message) || "Échec : rien n'a été changé." };
    }
    this._enCours = false; this._confirm = null; this._render();
  }
}

const CSS_COMPTES = `
ha-card { padding: 12px 16px; }
.titre { font-size: 1.1em; font-weight: 500; margin-bottom: 8px; }
.note { margin: 4px 0; color: var(--secondary-text-color, #666); }
.note.ok { color: var(--success-color, #2e7d32); }
.pers { border-top: 1px solid var(--divider-color, #ddd); padding: 8px 0; }
.pers:first-child { border-top: none; }
.nom { font-weight: 500; margin-bottom: 4px; }
.nom small { font-weight: 400; color: var(--secondary-text-color, #666); display: block; }
.cand { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 4px 0; }
.cand small { color: var(--secondary-text-color, #666); }
.conf { background: var(--secondary-background-color, #f2f2f2); border-radius: 8px; padding: 8px; margin: 4px 0 8px; }
.btns { display: flex; gap: 8px; margin-top: 6px; flex-wrap: wrap; }
.b { border: 1px solid var(--divider-color, #ddd); background: var(--card-background-color, #fff); color: var(--primary-text-color, #222);
  border-radius: 8px; padding: 6px 12px; font: inherit; cursor: pointer; min-height: 36px; }
.b.p { background: var(--primary-color, #03a9f4); color: var(--text-primary-color, #fff); border-color: var(--primary-color, #03a9f4); }
.b:disabled { opacity: .5; cursor: default; }
.msg { border-radius: 8px; padding: 6px 10px; margin-bottom: 8px; }
.msg.ok { background: rgba(46,125,50,.12); }
.msg.err { background: rgba(198,40,40,.12); }
.form { display: flex; flex-direction: column; gap: 4px; padding: 6px 0; }
.form label { font-size: .9em; }
.form input { font: inherit; padding: 8px; border-radius: 8px; border: 1px solid var(--divider-color, #bbb);
  background: var(--card-background-color, #fff); color: var(--primary-text-color, #222); min-height: 36px; box-sizing: border-box; width: 100%; }
.form .b { align-self: flex-start; margin-top: 4px; }
.aide.err { color: var(--error-color, #c62828); }
.tech { margin: 2px 0 4px; font-size: .85em; color: var(--secondary-text-color, #666); }
.pers.inv { background: rgba(255,152,0,.08); border-radius: 8px; padding: 8px; border-top: none; margin-bottom: 6px; }
`;

// personnes dont l'invitation UniFi est à renvoyer (attribut « personnes » du capteur, 1.5.2) ; jamais d'adresse
// 1.5.3 : aussi les invitations jamais parties ou pas encore acceptées (comptes créés par Home Assistant)
const invitationsARenvoyer = (a) => Object.entries((a && a.personnes) || {})
  .map(([cle, p]) => {
    if (!p) return null;
    const st = p.invitation_statut || (p.invitation_a_renvoyer ? "refusee" : null);
    if (!["refusee", "pas_envoyee", "envoyee"].includes(st)) return null;
    return { cle, nom: p.nom || cle, statut: st, nomUnifi: p.nom_dans_unifi || "",
      depuis: (p.invitation_a_renvoyer && p.invitation_a_renvoyer.depuis) || "", envoi: p.invitation || "" };
  }).filter(Boolean);

const texteInvitation = (x) => x.statut === "refusee"
  ? `la console UniFi n'a pas envoyé son invitation${x.depuis ? ` (refus depuis le ${dateCourte(x.depuis)})` : ""} : aucun e-mail n'est parti.`
  : x.statut === "pas_envoyee" ? "son invitation n'est pas encore partie."
  : `invitation envoyée${x.envoi ? ` le ${dateCourte(x.envoi)}` : ""}, pas encore acceptée.`;

const dateCourte = (iso) => { const d = new Date(iso); return isNaN(d) ? "" : d.toLocaleDateString("fr-FR", { day: "2-digit", month: "2-digit" }); };

// détail du dernier refus pour l'administrateur : étape et code de la console, jamais le texte anglais en premier
const detailTechnique = (a, cle) => {
  const r = a && a.personnes && a.personnes[cle] && a.personnes[cle].dernier_refus;
  if (!r || !r.code) return "";
  return `<p class="tech">Détail : ${esc(r.code)} à l'étape « ${esc(r.etape || "?")} »${r.t ? `, le ${esc(dateCourte(r.t))}` : ""}.</p>`;
};

// même règle que le module (nom_famille) : lettres, espaces, apostrophes, traits d'union, 40 caractères au plus
const nomFamilleValide = (v) => { const t = String(v || "").replace(/\s+/g, " ").trim(); return t.length > 0 && t.length <= 40 && /^[\p{L}][\p{L} '’-]*$/u.test(t); };

// même règle que le module : une seule « @ », pas d'espace, de guillemet, de chevron, de virgule ni de parenthèse
const emailValide = (v) => { const a = String(v || "").trim(); return a.length <= 254 && /^[^@\s"'<>,;()]+@[^@\s"'<>,;()]+\.[A-Za-z]{2,}$/.test(a); };

if (!customElements.get("code-pin-comptes-card")) {
  customElements.define("code-pin-comptes-card", CodePinComptesCard);
  window.customCards = window.customCards || [];
  window.customCards.push({ type: "code-pin-comptes-card", name: "Codes d'accès · comptes UniFi à relier",
    description: "Administrateurs : relier les personnes à leur compte UniFi Access" });
}
