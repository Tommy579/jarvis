"""Catalogue des modeles 3D de composants fournis avec l'interface (web/public/models).

Le modele de langage choisit un identifiant ; s'il l'oublie ou se trompe, `infer_model` le
retrouve d'apres le nom du composant. Sans correspondance, l'interface dessine une forme simple.
"""

from __future__ import annotations

import re
import unicodedata

# Ordre significatif : le premier motif trouve l'emporte, donc du plus precis au plus general.
_PATTERNS: tuple[tuple[str, str], ...] = (
    ("pi_camera", r"camera|webcam|\bcsi\b"),
    ("usb_dongle", r"dongle|(cle|adaptateur|antenne) (usb )?(wi-?fi|bluetooth)|wi-?fi usb"),
    ("pi_case", r"boitier|\bcase\b|coque|enclosure"),
    ("fan", r"ventilateur|ventilo|\bfan\b|refroidissement"),
    ("microsd", r"micro ?-?sd|carte sd|\bsd card\b"),
    ("ssd_nvme", r"nvme|\bm\.?2\b"),
    ("ssd_sata", r"\bssd\b|disque dur|\bhdd\b"),
    ("usb_key", r"cle usb|usb key|flash drive"),
    ("solar_panel", r"solaire|solar"),
    ("battery_9v", r"(pile|batterie|battery).*\b9 ?v"),
    ("lipo", r"li-?po|li-?ion|18650|batterie|battery|power ?bank"),
    ("coin_cell", r"cr2032|pile bouton|coin cell"),
    ("battery_aa", r"\bpiles?\b|\baa\b|coupleur"),
    (
        "power_adapter",
        r"\balim|chargeur|power supply|\bpsu\b|adaptateur secteur|bloc secteur|transfo",
    ),
    ("smart_plug", r"prise (connectee|murale|electrique|secteur)|smart plug"),
    ("raspberry_pi_zero", r"(raspberry|\brpi\b|\bpi\b).*zero"),
    ("pico", r"\bpico\b|rp2040|rp2350"),
    ("raspberry_pi_4", r"(raspberry|\brpi|\bpi).{0,8}\b[34]\b|\brpi ?[34]\b"),
    ("raspberry_pi_5", r"raspberry|\brpi ?5?\b|\bpi 5\b|framboise"),
    ("arduino_nano", r"arduino.*nano|\bnano\b"),
    ("arduino_uno", r"arduino|\buno\b|atmega"),
    ("esp8266", r"esp ?-?8266|wemos|d1 mini|nodemcu"),
    ("esp32_devkit", r"esp ?-?32"),
    ("breadboard", r"breadboard|plaque (d.essai|labdec|de prototypage)|labdec"),
    ("led_matrix", r"matrice.*led|led matrix|max7219"),
    ("neopixel_ring", r"(anneau|ring).*(led|neopixel)|neopixel ring"),
    ("neopixel_strip", r"(ruban|bande|strip).*(led|neopixel)|neopixel|ws2812"),
    ("light_bulb", r"ampoule|\blampe\b|light ?bulb"),
    ("led", r"\bleds?\b|diode electroluminescente"),
    ("potentiometer", r"potentiometre|potentiometer|\bpot\b"),
    ("resistor", r"resistance|resistor|\bohms?\b|Ω|ω"),
    ("ceramic_cap", r"condensateur.*(ceramique|nf\b)|ceramic cap"),
    ("capacitor", r"condensateur|capacitor|capacite\b"),
    ("mosfet", r"mosfet|to-?220|irf\d|irl\w?\d|regulateur|lm78"),
    ("transistor", r"transistor|2n2222|bc5\d\d|to-?92"),
    ("diode", r"diode|1n400\d"),
    ("relay_module", r"relais|relay"),
    ("servo_driver", r"pca9685|(driver|pilote).*servo"),
    ("servo", r"servo"),
    ("stepper", r"pas[ -]a[ -]pas|stepper|nema"),
    ("gear_motor", r"motoreducteur|gear ?motor|moteur tt"),
    ("dc_motor", r"moteur|motor"),
    ("dht11", r"\bdht ?\d*|\bam2302\b|humidite"),
    ("bme280", r"bm[ep] ?\d{3}|barometre|pression|temperature"),
    ("hcsr04", r"hc-?sr04|ultrason|ultrasonic|capteur de distance"),
    ("pir", r"\bpir\b|hc-?sr501|(capteur|detecteur) de (mouvement|presence)|motion sensor"),
    ("microphone", r"\bmicro\b|microphone|\bmems\b|inmp441"),
    ("speaker", r"haut-?parleur|enceinte|speaker"),
    ("buzzer", r"buzzer|piezo"),
    ("lcd1602", r"\blcd\b|1602"),
    ("oled", r"oled|ssd1306"),
    ("display_7seg", r"7 ?-?seg|sept segments|tm1637"),
    ("tft_screen", r"\btft\b|ecran tactile|touchscreen"),
    ("button", r"bouton|button|poussoir"),
    ("switch", r"interrupteur|\bswitch\b(?!.*(reseau|ethernet|port))"),
    (
        "devices",
        r"(telephone|smartphone|mobile).*(pc|ordi|laptop|tablette)|(pc|ordi).*(telephone|smartphone|mobile)|appareils|\bdevices\b|\bclients?\b",
    ),
    ("smartphone", r"telephone|smartphone|iphone|android|tablette|ipad|\bmobile\b"),
    ("laptop", r"laptop|macbook|(pc|ordinateur) portable|navigateur|interface web"),
    ("monitor", r"\becran\b|moniteur|monitor|television|\btv\b"),
    ("shield", r"tunnel|\bvpn\b|tailscale|wireguard|pare-?feu|firewall|chiffr|securite|\bauth"),
    ("router", r"\bbox\b|routeur|router|\bmodem\b|point d.acces|\bswitch\b|livebox|freebox"),
    ("antenna", r"antenne|antenna|\bwi-?fi\b|bluetooth|\blora\b|zigbee"),
    ("database", r"base de donnees|database|sqlite|postgres|\bsql\b|\bredis\b|\bbdd\b"),
    ("cloud", r"\bcloud\b|nuage|\baws\b|\bazure\b|\bgcp\b"),
    ("globe", r"\binternet\b|\bweb\b|\bdns\b"),
    ("server", r"serveur|\bserver\b|\bnas\b"),
    ("desktop_pc", r"\bpc\b|ordinateur|\btour\b|desktop"),
    ("dip8", r"ne ?555|\bdip-?8\b|\blm358\b|ampli op"),
    ("dip16", r"\bdip|circuit integre|74hc|l293|\bpuce\b"),
)
_COMPILED = tuple((model, re.compile(pattern)) for model, pattern in _PATTERNS)

COMPONENT_MODELS: tuple[str, ...] = tuple(sorted(model for model, _ in _PATTERNS))
_KNOWN = frozenset(COMPONENT_MODELS)

_KIND_DEFAULTS = {"led": "led", "resistor": "resistor", "button": "button"}
# Formes abstraites demandees explicitement : ne pas les remplacer par un objet.
_SHAPE_KINDS = frozenset({"wire", "arrow", "label", "svg_path", "cylinder", "sphere"})


def _normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return stripped.replace("\u2019", "'").replace("_", " ").lower()


def infer_model(
    kind: str,
    label: str,
    sublabel: str | None = None,
    requested: str | None = None,
    category: str = "hardware",
) -> str | None:
    """Retourne l'identifiant du modele 3D, ou None si le catalogue n'a pas ce composant."""

    if kind in _SHAPE_KINDS:
        return None
    wanted = _normalize(requested or "").strip().replace(" ", "_").replace("-", "_")
    if wanted in _KNOWN:
        return wanted
    if category in ("algorithm", "physics"):
        # « Pile », « moteur » ou « pression » y sont des notions, pas du materiel.
        return _KIND_DEFAULTS.get(kind)
    # Le nom prime sur le sous-titre, qui cite souvent un autre composant.
    text = _normalize(label)
    for model, pattern in _COMPILED:
        if pattern.search(text):
            return model
    if kind in _KIND_DEFAULTS:
        return _KIND_DEFAULTS[kind]
    if kind in ("board", "chip", "sensor") and sublabel:
        text = _normalize(sublabel)
        for model, pattern in _COMPILED:
            if pattern.search(text):
                return model
    return None
