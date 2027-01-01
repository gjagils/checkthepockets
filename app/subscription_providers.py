"""Bekende aanbieders en soorten vaste lasten voor de abonnementenpagina (ACT-62).

Een vaste lijst, geen AI: de naam van een tegenpartij verlaat de app niet. `keywords` worden
vergeleken met de genormaliseerde naam (`category_suggest.normalize_name`: kleine letters, geen
leestekens of rechtsvormen) en moeten als hele woorden voorkomen. `url` is de pagina waar je na
inloggen opzegt of je abonnement beheert; ontbreekt die, dan toont de pagina alleen de uitleg en
het opzegbericht. Links zijn op 2026-12-31 gecontroleerd op bereikbaarheid, niet op de stappen erna.
"""
from __future__ import annotations

from dataclasses import dataclass

# Soorten die als abonnement tellen (code -> label).
SUBSCRIPTION_KINDS = {
    "streaming": "Streaming",
    "music": "Muziek",
    "software": "Software en cloud",
    "telecom": "Telefoon, internet en tv",
    "sport": "Sport",
    "news": "Nieuws en lezen",
    "gaming": "Games",
    "lottery": "Loterij",
    "charity": "Goede doelen",
    "membership": "Lidmaatschap",
    "transport": "Vervoer",
    "other": "Overig",
}
# Vaste lasten die je niet zomaar opzegt (wel overstappen of wijzigen); apart getoond.
FIXED_COST_KINDS = {
    "insurance": "Verzekering",
    "energy": "Energie en water",
    "housing": "Wonen",
    "government": "Belasting en overheid",
    "care": "Kinderopvang en school",
    "finance": "Lening en lease",
}
KIND_LABELS = {**SUBSCRIPTION_KINDS, **FIXED_COST_KINDS}

_APP_STORE = "Loopt het via Apple of Google Play, zeg dan daar op: het abonnement staat bij je Apple- of Google-account."
_SWITCH = "Stap je over naar een andere aanbieder, dan zegt die meestal voor je op (overstapservice)."


@dataclass(frozen=True)
class Provider:
    name: str
    kind: str
    keywords: tuple[str, ...]
    url: str | None = None
    how: str | None = None
    use_own_name: bool = False   # verzamelnaam: toon de tegenpartij zoals die op het afschrift staat


PROVIDERS: tuple[Provider, ...] = (
    # Streaming
    Provider("Netflix", "streaming", ("netflix",), "https://www.netflix.com/cancelplan",
             "Account > Lidmaatschap opzeggen. Je kijkt door tot het einde van de betaalde periode."),
    Provider("Disney+", "streaming", ("disney plus", "disneyplus", "disney"),
             "https://www.disneyplus.com/account/subscription", "Account > Abonnement > Abonnement opzeggen."),
    Provider("Videoland", "streaming", ("videoland",), "https://www.videoland.com/account",
             "Mijn account > Abonnement > Opzeggen."),
    Provider("HBO Max", "streaming", ("hbo max", "hbomax", "hbo"), "https://www.hbomax.com/nl/nl",
             "Profiel > Instellingen > Abonnement. " + _APP_STORE),
    Provider("Amazon Prime", "streaming", ("amazon prime", "prime video", "amzn prime", "amznprime"),
             "https://www.amazon.nl/gp/primecentral", "Prime-lidmaatschap beheren > Lidmaatschap beëindigen."),
    Provider("Viaplay", "streaming", ("viaplay",), "https://account.viaplay.com/", "Account > Abonnement > Opzeggen."),
    Provider("SkyShowtime", "streaming", ("skyshowtime",), "https://www.skyshowtime.com/nl", "Account > Abonnement > Opzeggen."),
    Provider("NPO Plus", "streaming", ("npo plus", "npo start", "npo"), "https://npo.nl/start", "Account > Abonnement > Stopzetten."),
    Provider("YouTube Premium", "streaming", ("youtube", "youtubepremium"), "https://www.youtube.com/paid_memberships",
             "Lidmaatschappen > Lidmaatschap beheren > Deactiveren."),
    Provider("Apple (iCloud, tv, muziek, apps)", "software", ("apple com bill", "apple com", "apple", "itunes"),
             "https://apps.apple.com/account/subscriptions",
             "Alle abonnementen via je Apple-account staan op één pagina; kies het abonnement en dan Zeg op."),
    Provider("Google (Play, One)", "software", ("google play", "google one", "google storage", "google"),
             "https://play.google.com/store/account/subscriptions",
             "Betalingen en abonnementen > Abonnementen; kies het abonnement en dan Opzeggen."),
    # Muziek en luisteren
    Provider("Spotify", "music", ("spotify",), "https://www.spotify.com/nl/account/cancel/",
             "Account > Abonnement > Premium opzeggen."),
    Provider("Deezer", "music", ("deezer",), None, "Accountinstellingen > Mijn abonnement beheren > Opzeggen. " + _APP_STORE),
    Provider("Tidal", "music", ("tidal",), None, "Account > Abonnement > Opzeggen."),
    Provider("Audible", "news", ("audible",), "https://www.audible.com/account/overview", "Accountgegevens > Lidmaatschap opzeggen."),
    Provider("Storytel", "news", ("storytel",), None, "Mijn account > Abonnement > Opzeggen."),
    Provider("Kobo Plus", "news", ("kobo plus", "kobo"), None, "Mijn account > Abonnementen > Opzeggen."),
    Provider("Podimo", "news", ("podimo",), None, "Instellingen > Abonnement > Opzeggen."),
    # Software en cloud
    Provider("Microsoft (365, Xbox)", "software", ("microsoft", "msbill", "xbox"), "https://account.microsoft.com/services",
             "Services en abonnementen > Beheren > Abonnement annuleren."),
    Provider("Adobe", "software", ("adobe",), "https://account.adobe.com/plans",
             "Abonnementen > Abonnement beheren > Opzeggen. Let op: bij een jaarcontract kan een afkoopsom gelden."),
    Provider("Dropbox", "software", ("dropbox",), "https://www.dropbox.com/account/plan", "Abonnement > Abonnement opzeggen."),
    Provider("ChatGPT (OpenAI)", "software", ("openai", "chatgpt"), "https://chatgpt.com/",
             "Instellingen > Abonnement > Beheren > Abonnement opzeggen."),
    Provider("Claude (Anthropic)", "software", ("anthropic", "claude ai", "claude"), "https://claude.ai/settings/billing",
             "Instellingen > Facturering > Abonnement opzeggen."),
    Provider("GitHub", "software", ("github",), "https://github.com/settings/billing", "Billing and licensing > abonnement of plan aanpassen."),
    Provider("Canva", "software", ("canva",), None, "Instellingen > Facturering en abonnementen > Abonnement opzeggen."),
    Provider("LinkedIn Premium", "software", ("linkedin",), "https://www.linkedin.com/premium/manage", "Premium-abonnement beheren > Abonnement opzeggen."),
    Provider("Strava", "sport", ("strava",), "https://www.strava.com/account", "Instellingen > Mijn account > Abonnement opzeggen. " + _APP_STORE),
    Provider("Headspace", "software", ("headspace",), None, "Account > Abonnement beheren. " + _APP_STORE),
    Provider("Duolingo", "software", ("duolingo",), None, _APP_STORE),
    # Games
    Provider("PlayStation", "gaming", ("playstation", "sony interactive"), None,
             "Accountbeheer > Abonnement > Automatisch verlengen uitzetten."),
    Provider("Nintendo", "gaming", ("nintendo",), None, "Nintendo eShop > Accountinformatie > Automatische verlenging beëindigen."),
    # Telefoon, internet en tv
    Provider("KPN", "telecom", ("kpn",), "https://mijn.kpn.com/", "Mijn KPN > Abonnement > Opzeggen. " + _SWITCH),
    Provider("Ziggo", "telecom", ("ziggo",), "https://www.ziggo.nl/mijn-ziggo", "Mijn Ziggo > Abonnement opzeggen. " + _SWITCH),
    Provider("Odido", "telecom", ("odido", "t mobile", "tmobile"), "https://www.odido.nl/my", "My Odido > Abonnement > Opzeggen. " + _SWITCH),
    Provider("Vodafone", "telecom", ("vodafone",), "https://www.vodafone.nl/my", "My Vodafone > Abonnement > Opzeggen. " + _SWITCH),
    Provider("Simyo", "telecom", ("simyo",), "https://mijn.simyo.nl/", "Mijn Simyo > Abonnement > Opzeggen. " + _SWITCH),
    Provider("Ben", "telecom", ("ben nederland", "ben mobiel"), "https://www.ben.nl/ikben", "Ik ben Ben > Abonnement > Opzeggen. " + _SWITCH),
    Provider("Lebara", "telecom", ("lebara",), None, "Mijn Lebara > Abonnement opzeggen. " + _SWITCH),
    Provider("Youfone", "telecom", ("youfone",), None, "Mijn Youfone > Abonnement opzeggen. " + _SWITCH),
    Provider("hollandsnieuwe", "telecom", ("hollandsnieuwe", "hollands nieuwe"), None, "Mijn hollandsnieuwe > Opzeggen. " + _SWITCH),
    Provider("Delta", "telecom", ("delta fiber", "delta fiber netwerk", "caiway"), None, "Mijn Delta > Opzeggen. " + _SWITCH, use_own_name=True),
    Provider("Budget Thuis/Mobiel", "telecom", ("budget mobiel", "budget thuis", "budget alles in 1"), None, "Mijn Budget > Opzeggen. " + _SWITCH, use_own_name=True),
    # Sport
    Provider("Basic-Fit", "sport", ("basic fit", "basicfit"), "https://my.basic-fit.com/",
             "My Basic-Fit > Lidmaatschap > Opzeggen. Na de eerste contractperiode is de opzegtermijn een maand."),
    Provider("SportCity", "sport", ("sportcity",), None, "Opzeggen via Mijn SportCity of het opzegformulier op de website."),
    Provider("TrainMore", "sport", ("trainmore",), None, "Opzeggen via je account op de website."),
    Provider("Fit For Free", "sport", ("fit for free", "fitforfree"), None, "Opzeggen via Mijn Fit For Free."),
    Provider("Anytime Fitness", "sport", ("anytime fitness",), None, "Opzeggen bij je eigen club (per e-mail of aan de balie)."),
    Provider("Urban Sports Club", "sport", ("urban sports", "onefit"), None, "Instellingen > Lidmaatschap > Opzeggen."),
    Provider("Zwift", "sport", ("zwift",), None, "Account > Lidmaatschap > Opzeggen."),
    # Nieuws en lezen
    Provider("NRC", "news", ("nrc",), None, "Mijn NRC > Abonnement > Opzeggen."),
    Provider("DPG Media (Volkskrant, AD, Trouw, Parool)", "news",
             ("dpg media", "volkskrant", "algemeen dagblad", "trouw", "parool"), None,
             "Opzeggen via de servicepagina van je krant, onder Abonnement.", use_own_name=True),
    Provider("De Telegraaf / Mediahuis", "news", ("telegraaf", "mediahuis"), None, "Mijn account > Abonnement > Opzeggen.", use_own_name=True),
    Provider("Het Financieele Dagblad", "news", ("financieele dagblad", "fd mediagroep"), None, "Mijn FD > Abonnement > Opzeggen."),
    Provider("De Correspondent", "news", ("correspondent",), None, "Account > Lidmaatschap > Opzeggen."),
    # Loterijen
    Provider("Nationale Postcode Loterij", "lottery", ("postcode loterij", "postcodeloterij"), "https://www.postcodeloterij.nl/klantenservice",
             "Opzeggen kan online via de klantenservice of telefonisch; je speelt de lopende maand nog mee."),
    Provider("VriendenLoterij", "lottery", ("vriendenloterij", "vrienden loterij", "bankgiro loterij"), "https://www.vriendenloterij.nl/klantenservice",
             "Opzeggen kan online via de klantenservice of telefonisch."),
    Provider("Staatsloterij / Lotto", "lottery", ("staatsloterij", "nederlandse loterij", "lotto"), None,
             "Mijn account > Abonnementen > Stopzetten.", use_own_name=True),
    # Lidmaatschap, boodschappen, vervoer
    Provider("ANWB", "membership", ("anwb",), "https://www.anwb.nl/mijn-anwb",
             "Mijn ANWB > Lidmaatschap. Het lidmaatschap loopt per kalenderjaar; zeg op voor 1 december."),
    Provider("HelloFresh", "membership", ("hellofresh", "hello fresh"), "https://www.hellofresh.nl/account-settings",
             "Accountinstellingen > Abonnement > Abonnement annuleren. Doe dit voor de wekelijkse deadline."),
    Provider("bol Select", "membership", ("bol select",), None, "Account > Select > Select stopzetten."),
    Provider("Albert Heijn Premium", "membership", ("ah premium", "albert heijn premium"), None, "Mijn AH > Premium > Opzeggen."),
    Provider("Picnic", "membership", ("picnic",), None, "Opzeggen in de app."),
    Provider("Swapfiets", "transport", ("swapfiets",), None, "Opzeggen in de app; opzegtermijn een maand."),
    Provider("NS", "transport", ("ns reizigers", "ns groep", "ns flex", "nederlandse spoorwegen"), "https://www.ns.nl/mijnns",
             "Mijn NS > Mijn abonnementen > Wijzigen of opzeggen.", use_own_name=True),
)

# Woorden in de naam van de tegenpartij (genormaliseerd) per soort, voor wie niet in de lijst staat.
_KIND_WORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("insurance", ("verzekering", "verzekeringen", "verzekeraar", "zorgverzekeraar", "zilveren kruis", "cz", "vgz", "menzis",
                   "dsw", "onvz", "fbto", "centraal beheer", "interpolis", "nationale nederlanden", "asr", "aegon", "ohra",
                   "inshared", "unive", "univé", "allianz", "ditzo", "zorg en zekerheid", "anderzorg", "das rechtsbijstand",
                   "arag", "dela", "monuta", "yarden")),
    ("energy", ("energie", "vattenfall", "essent", "eneco", "greenchoice", "energiedirect", "oxxio", "vandebron", "engie",
                "frank energie", "tibber", "zonneplan", "vitens", "evides", "brabant water", "pwn", "waternet", "dunea",
                "oasen", "wml", "waterbedrijf", "drinkwater", "stadsverwarming")),
    ("housing", ("hypotheek", "hypotheken", "huur", "verhuur", "woningstichting", "woningbouwvereniging", "woonstichting",
                 "vve", "vereniging van eigenaren", "erfpacht")),
    ("government", ("belastingdienst", "belastingen", "gemeente", "waterschap", "hoogheemraadschap", "gblt", "bsgr",
                    "cocensus", "svhw", "cjib", "duo", "rdw", "belastingsamenwerking")),
    ("care", ("kinderopvang", "kinderdagverblijf", "peuterspeelzaal", "bso", "gastouder", "school", "scholen", "ouderbijdrage")),
    ("finance", ("lease", "leasing", "krediet", "lening", "financiering", "aflossing")),
    ("lottery", ("loterij",)),
    ("charity", ("unicef", "rode kruis", "kwf", "wnf", "wereld natuur fonds", "greenpeace", "amnesty",
                 "artsen zonder grenzen", "hartstichting", "oxfam", "natuurmonumenten", "kika", "unhcr", "war child",
                 "dierenbescherming", "leger des heils", "cliniclowns")),
    ("sport", ("sportschool", "fitness", "gym", "sportvereniging", "voetbalvereniging", "hockeyclub", "tennisvereniging",
               "zwembad", "yoga")),
    ("telecom", ("telecom", "mobiel", "glasvezel", "internet")),
    ("news", ("dagblad", "krant", "magazine", "tijdschrift", "uitgeverij")),
)

# Woorden in de (hoofd)categorie van de gebruiker per soort; alleen gebruikt als de naam niets zegt.
_CATEGORY_WORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("insurance", ("verzeker",)),
    ("housing", ("hypothe", "huur", "wonen", "woning")),
    ("government", ("belasting", "gemeente", "overheid", "waterschap")),
    ("care", ("kinderopvang", "school", "opvang", "gastouder")),
    ("finance", ("lening", "lease", "krediet", "aflossing")),
    ("charity", ("goede doel", "donatie", "giften")),
    ("lottery", ("loterij",)),
    ("energy", ("energie", "gas", "water", "licht", "elektra", "stroom")),
    ("sport", ("sport", "fitness")),
    ("telecom", ("telefoon", "internet", "mobiel", "telecom")),
    ("streaming", ("streaming", "televisie")),
    ("news", ("krant", "tijdschrift", "lezen")),
)


def _has_words(name: str, words: str) -> bool:
    return f" {words} " in f" {name} "


def find_provider(name: str) -> Provider | None:
    """De bekende aanbieder bij een genormaliseerde tegenpartijnaam, of None."""
    if not name:
        return None
    for provider in PROVIDERS:
        if any(_has_words(name, keyword) for keyword in provider.keywords):
            return provider
    return None


def kind_from_name(name: str) -> str | None:
    for kind, words in _KIND_WORDS:
        if any(_has_words(name, word) for word in words):
            return kind
    return None


def kind_from_category(category_text: str) -> str | None:
    """Soort op basis van de categorienaam van de gebruiker (deel van een woord volstaat)."""
    text = (category_text or "").lower()
    if not text:
        return None
    for kind, words in _CATEGORY_WORDS:
        if any(word in text for word in words):
            return kind
    return None
