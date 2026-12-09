# Codes d'accès (Home Assistant)

Code personnel pour les actions sensibles : portes, serrures, alarmes, surveillance, détections des caméras…

- **Code par personne**, vérifié par Home Assistant (jamais par la carte), stocké haché (PBKDF2-SHA256).
- **Tablettes murales** : comptes dont le nom contient « TabDomo » (réglable) → on choisit sa photo puis on tape son code. Le journal indique « Julie (tablette Salon) ».
- **Blocage** : 5 codes faux → code bloqué 5 min (puis 10, 20, 40, 1 h) ; 10 codes faux sur un même appareil en 15 min → appareil bloqué 15 min. Alerte des administrateurs.
- **Entités protégées** : celles qui portent l'étiquette « Protégé par code » (créée à l'installation).
- **Commandes directes** (tuile classique, API, script lancé par un utilisateur) sur une entité protégée : signalées en mode *observation*, annulées et signalées en mode *blocage* (porte refermée, serrure reverrouillée, alarme réarmée, interrupteur remis). Les automatisations ne sont jamais contrôlées.
- **Deux Home Assistant** : codes et blocages synchronisés automatiquement par les liaisons *Remote Home Assistant* existantes (ou une adresse + jeton administrateur dans les options). Une action sur une entité vue par la liaison (ex. `cover.grange_porte_ecurie` à la Maison) est exécutée par l'autre Home Assistant, code vérifié.

## Clavier UniFi Access (facultatif)

- Le code personnel est posé sur le compte UniFi Access de la personne, pour les portes choisies (ex. le portail). Home Assistant ne garde jamais le code en clair : seule l'empreinte du code posé est notée.
- Droits et horaires donnés par le module « Rôles et accès » s'il est installé, sinon toute personne d'un compte actif.
- Seules les politiques et horaires nommés « HA · … » sont créés et modifiés dans UniFi ; les comptes UniFi ne sont jamais supprimés ni désactivés.
- Un code tapé sur un autre site relié est aussi posé sur le clavier de ce site.
- Capteur de diagnostic `sensor.codes_d_acces_clavier_<lieu>` : état de chaque personne, jamais de code, d'empreinte ni d'adresse.

### Relier une personne à son compte UniFi (1.5.0)

- **Réglages** (Paramètres › Appareils et services › Codes d'accès › Configurer, après le choix des portes) : pour chaque personne, une liste des comptes UniFi Access lus sur la console (nom, adresse oui/non, code oui/non, statut ; « ≈ » = compte qui lui ressemble), plus « Créer un compte UniFi » et « Ne pas relier ». Vide = automatique, par le nom ou « Noms dans UniFi » (comme avant). Rien n'est présélectionné sauf un compte déjà choisi ou déjà en service et qui marche. Un compte ne peut servir qu'à une personne.
- **Tableau Admin** : carte `custom:code-pin-comptes-card` (personnes sans compte UniFi qui marche, comptes candidats, bouton « Relier » avec confirmation). Elle appelle l'action `code_pin.relier_compte` (`personne`, `compte` : identifiant UniFi, `__creer__` ou `__aucun__`), réservée aux administrateurs ; le compte est relu sur la console avant d'être accepté.
- **Alerte « À relier »** : quand un compte UniFi ressemble à une personne sans compte qui marche, une notification aux administrateurs, une seule fois par couple personne / compte.
- **Créer un compte** (réglages : « Créer un compte UniFi », ou carte Admin : « Créer son compte ») : il faut d'abord l'adresse e-mail de la personne dans « Adresses e-mail pour UniFi » (sans adresse, rien n'est créé et c'est dit). Au tour suivant (moins d'une minute), Home Assistant crée le compte UniFi (prénom et nom de la personne, ou ceux de « Noms dans UniFi » ; ID employé `ha-<personne>` ; date d'arrivée) et UniFi envoie l'invitation par e-mail. La personne accepte l'invitation, puis tape son code une fois sur un écran d'ici : la règle « HA · … » et le code sont alors posés. Le capteur de diagnostic et la carte montrent l'état (compte créé, invitation envoyée, en attente du code). Un refus de UniFi n'est pas réessayé en boucle (nouvel essai après un changement de réglage) ; un code refusé parce que « déjà utilisé » (resté sur une fiche supprimée dans UniFi) est signalé aux administrateurs.
- **Depuis le tableau Admin, sans passer par les réglages (1.5.1)** : pour une personne sans adresse réglée, la carte montre « Adresse e-mail de <prénom> » (et « Nom de famille », facultatif, quand seul le prénom est connu ; sinon UniFi affiche « Prénom · »). « Créer son compte UniFi » s'active quand l'adresse a une forme valide, puis demande confirmation. La commande WebSocket `code_pin/creer_compte` (administrateurs ; pas une action, pour que l'adresse ne passe dans aucun événement enregistré) vérifie l'adresse, refuse une adresse déjà réglée pour une autre personne ou déjà portée par un compte UniFi, l'enregistre dans « Adresses e-mail pour UniFi » (le nom dans « Noms dans UniFi »), choisit « Créer un compte » et la création suit comme ci-dessus. L'adresse n'apparaît jamais dans le capteur, le journal ni un événement (seulement « adresse réglée : oui »).
- **Invitation refusée par la console (1.5.2)** : si la console UniFi refuse d'envoyer l'invitation (cas réel : `CODE_SYSTEM_ERROR`), le code est quand même posé (droit « HA · » puis code), l'invitation est notée « à renvoyer » (`invitation_a_renvoyer` dans le capteur : code de la console et dates, jamais l'adresse), les administrateurs reçoivent une seule alerte avec le chemin (console UniFi › Paramètres › Personnes › « Invitation en attente » › Renvoyer l'invitation), et un nouvel essai a lieu au plus toutes les 6 h. Dès que l'adresse est vérifiée dans UniFi, la ligne disparaît et plus rien n'est envoyé. Si la console refuse aussi le code, la personne lit « son invitation UniFi est à renvoyer » au lieu du texte anglais de la console ; le détail (code, étape) reste dans la carte Admin. Le nom de famille est exigé quand la personne n'a qu'un prénom (plus de « Prénom · » dans UniFi).
- Changer de compte retire le code et les droits « HA · » de l'ancien compte ; la personne retape son code une fois (une fenêtre le lui propose). Les comptes UniFi ne sont jamais supprimés.

## Carte

```yaml
type: custom:code-pin-card
title: Accès Grange
entities:
  - cover.porte_ecurie
  - entity: input_boolean.vigilance_active
    name: Surveillance
mon_code: true      # « Définir / changer mon code »
gestion: false      # administrateurs : codes de la famille, synchronisation
journal: false      # administrateurs : 30 derniers jours
```

## Limites

- Home Assistant n'a pas de droits par entité : une commande directe ne peut pas être empêchée, seulement annulée aussitôt (≈ 2 s) et signalée.
- Une automatisation lancée à la main (`automation.trigger`) et les commandes HomeKit / Matter (sans compte) ne sont pas contrôlées. Pour empêcher qu'on désactive une automatisation de sécurité, lui mettre l'étiquette.
- Le compte du jeton de liaison (« Liaison ») est accepté pour la synchronisation sans être administrateur (option « Comptes de liaison ») ; ses commandes directes sont signalées « (ou via l'autre Home Assistant) ».
- Les codes de 4 chiffres résistent mal à un attaquant ayant accès aux fichiers ou aux sauvegardes : préférer 6 chiffres.

## Tests

`tests/test_pin.py` et `tests/test_comptes.py` (fonctions pures), `tests/test_ha_comptes.py` (comptes UniFi à relier dans Home Assistant, console simulée : `tests/lancer.sh`), `tests/card_comptes_test.py` et `tests/card_creer_test.py` (carte des comptes dans Chromium, 390 / 800 / 1300 px), `tests/bench_code_pin.py` (77 contrôles sur deux Home Assistant réels reliés par Remote Home Assistant), `tests/card_test.py` (32 contrôles dans Chromium : tablette, téléphone, administrateur).
