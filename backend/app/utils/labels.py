"""Public-label classification.

One place that answers: "given a free-text address label from a public source,
which VASP or risk entity is this, if any?"

Two consumers share it so they can never disagree:

* ``scripts/build_registry.py`` - bulk classification of the Etherscan public
  label snapshot into ``vasp_registry.live.json``.
* ``app/providers/blockscout.py`` - realtime classification of a single address
  name returned by the Blockscout API.

Honesty rules:
  * A label is only recognised when it matches a known service by an explicit
    rule. Unrecognised labels return ``None`` - never a guess.
  * ``source_confidence`` reflects what the *source* is, and is supplied by the
    caller, because the same name means different things coming from a
    government list versus a community scrape.
  * Matching is conservative: a token boundary is required, so ``"gemini"``
    matches ``"Gemini 3"`` but ``"okx"`` does not match ``"tokxyz"``.
"""

from __future__ import annotations

import re
from typing import Dict, List, NamedTuple, Optional, Tuple

from ..core.constants import (
    ENTITY_HIGH_RISK_SERVICE,
    ENTITY_MIXER,
    ENTITY_SANCTIONED,
)


class VaspDefinition(NamedTuple):
    """A recognised VASP."""

    vasp_id: str
    name: str
    category: str
    jurisdiction: str


class RiskDefinition(NamedTuple):
    """A recognised non-VASP risk entity."""

    entity_id: str
    name: str
    entity_type: str
    category: str


#: keyword -> VASP. Keys are lowercase; several keys may map to one vasp_id.
VASP_KEYWORDS: Dict[str, VaspDefinition] = {}


def _vasp(
    keywords: Tuple[str, ...],
    vasp_id: str,
    name: str,
    category: str = "centralized_exchange",
    jurisdiction: str = "GLOBAL",
) -> None:
    definition = VaspDefinition(vasp_id, name, category, jurisdiction)
    for keyword in keywords:
        VASP_KEYWORDS[keyword] = definition


# --- global exchanges ---------------------------------------------------------
_vasp(("binance", "binance-us", "binance.us"), "binance", "Binance")
_vasp(("coinbase",), "coinbase", "Coinbase", jurisdiction="US")
_vasp(("kraken",), "kraken", "Kraken", jurisdiction="US")
_vasp(("okx", "okex"), "okx", "OKX")
_vasp(("bitfinex",), "bitfinex", "Bitfinex")
_vasp(("huobi", "htx"), "huobi", "Huobi / HTX")
_vasp(("kucoin",), "kucoin", "KuCoin")
_vasp(("gate-io", "gate.io", "gateio"), "gateio", "Gate.io")
_vasp(("bybit",), "bybit", "Bybit")
_vasp(("crypto-com", "crypto.com", "cryptocom"), "cryptocom", "Crypto.com", jurisdiction="SG")
_vasp(("bitstamp",), "bitstamp", "Bitstamp", jurisdiction="EU")
_vasp(("gemini",), "gemini", "Gemini", jurisdiction="US")
_vasp(("bittrex",), "bittrex", "Bittrex", jurisdiction="US")
_vasp(("poloniex",), "poloniex", "Poloniex")
_vasp(("mexc", "mxc"), "mexc", "MEXC")
_vasp(("bitget",), "bitget", "Bitget")
_vasp(("whitebit",), "whitebit", "WhiteBIT")
_vasp(("lbank",), "lbank", "LBank")
_vasp(("bitmart",), "bitmart", "BitMart")
_vasp(("hotbit",), "hotbit", "Hotbit")
_vasp(("phemex",), "phemex", "Phemex")
_vasp(("probit",), "probit", "ProBit")
_vasp(("coinex",), "coinex", "CoinEx")
_vasp(("digifinex",), "digifinex", "DigiFinex")
_vasp(("bibox",), "bibox", "Bibox")
_vasp(("bingx",), "bingx", "BingX")
_vasp(("xt-com", "xt.com"), "xtcom", "XT.com")
_vasp(("ascendex", "bitmax"), "ascendex", "AscendEX")
_vasp(("nexo",), "nexo", "Nexo", category="lender")
_vasp(("cex-io", "cex.io"), "cexio", "CEX.IO")
_vasp(("bitpanda",), "bitpanda", "Bitpanda", jurisdiction="EU")
_vasp(("kriptomat",), "kriptomat", "Kriptomat", jurisdiction="EU")
_vasp(("changelly",), "changelly", "Changelly", category="instant_exchanger")
_vasp(("simpleswap",), "simpleswap", "SimpleSwap", category="instant_exchanger")
_vasp(("fixedfloat", "fixed-float"), "fixedfloat", "FixedFloat", category="instant_exchanger")

# --- derivatives --------------------------------------------------------------
_vasp(("bitmex",), "bitmex", "BitMEX", category="derivatives_exchange")
_vasp(("deribit",), "deribit", "Deribit", category="derivatives_exchange")

# --- India (SAHYOG-relevant jurisdiction) ------------------------------------
_vasp(("wazirx",), "wazirx", "WazirX", jurisdiction="IN")
_vasp(("coindcx",), "coindcx", "CoinDCX", jurisdiction="IN")
_vasp(("zebpay",), "zebpay", "ZebPay", jurisdiction="IN")
_vasp(("bitbns",), "bitbns", "Bitbns", jurisdiction="IN")
_vasp(("coinswitch",), "coinswitch", "CoinSwitch", jurisdiction="IN")
_vasp(("giottus",), "giottus", "Giottus", jurisdiction="IN")
_vasp(("unocoin",), "unocoin", "Unocoin", jurisdiction="IN")
_vasp(("buyucoin",), "buyucoin", "BuyUcoin", jurisdiction="IN")
_vasp(("bitbase",), "bitbase", "BitBase", jurisdiction="IN")

# --- Asia-Pacific -------------------------------------------------------------
_vasp(("upbit",), "upbit", "Upbit", jurisdiction="KR")
_vasp(("bithumb",), "bithumb", "Bithumb", jurisdiction="KR")
_vasp(("coinone",), "coinone", "Coinone", jurisdiction="KR")
_vasp(("korbit",), "korbit", "Korbit", jurisdiction="KR")
_vasp(("gopax",), "gopax", "GOPAX", jurisdiction="KR")
_vasp(("coincheck",), "coincheck", "Coincheck", jurisdiction="JP")
_vasp(("bitflyer",), "bitflyer", "bitFlyer", jurisdiction="JP")
# "liquid" alone collides with DeFi liquidity/liquid-staking names, so the
# exchange is only matched on its unambiguous forms.
_vasp(("liquid-global", "liquid-exchange", "quoine"), "liquid", "Liquid", jurisdiction="JP")
_vasp(("bitbank",), "bitbank", "bitbank", jurisdiction="JP")
_vasp(("zaif",), "zaif", "Zaif", jurisdiction="JP")
_vasp(("indodax",), "indodax", "Indodax", jurisdiction="ID")
_vasp(("tokocrypto",), "tokocrypto", "Tokocrypto", jurisdiction="ID")
_vasp(("bitkub",), "bitkub", "Bitkub", jurisdiction="TH")
_vasp(("max-maicoin", "maicoin"), "maicoin", "MaiCoin / MAX", jurisdiction="TW")
_vasp(("btse",), "btse", "BTSE")
_vasp(("independent-reserve",), "independentreserve", "Independent Reserve", jurisdiction="AU")
_vasp(("btcmarkets", "btc-markets"), "btcmarkets", "BTC Markets", jurisdiction="AU")
_vasp(("coinspot",), "coinspot", "CoinSpot", jurisdiction="AU")
_vasp(("swyftx",), "swyftx", "Swyftx", jurisdiction="AU")
_vasp(("easycrypto",), "easycrypto", "Easy Crypto", jurisdiction="NZ")

# --- EMEA / LATAM -------------------------------------------------------------
_vasp(("luno",), "luno", "Luno")
_vasp(("valr",), "valr", "VALR", jurisdiction="ZA")
_vasp(("bitso",), "bitso", "Bitso", jurisdiction="MX")
_vasp(("mercado-bitcoin", "mercadobitcoin"), "mercadobitcoin", "Mercado Bitcoin", jurisdiction="BR")
_vasp(("foxbit",), "foxbit", "Foxbit", jurisdiction="BR")
_vasp(("novadax",), "novadax", "NovaDAX", jurisdiction="BR")
_vasp(("buda",), "buda", "Buda.com", jurisdiction="CL")
_vasp(("ripio",), "ripio", "Ripio", jurisdiction="AR")
_vasp(("lemon-cash", "lemoncash"), "lemoncash", "Lemon Cash", jurisdiction="AR")
_vasp(("bitvavo",), "bitvavo", "Bitvavo", jurisdiction="NL")
_vasp(("coinbene",), "coinbene", "CoinBene")
_vasp(("btcturk", "btc-turk"), "btcturk", "BtcTurk", jurisdiction="TR")
_vasp(("paribu",), "paribu", "Paribu", jurisdiction="TR")
_vasp(("rain-financial",), "rain", "Rain", jurisdiction="BH")
_vasp(("bitoasis", "bitoasis-mena"), "bitoasis", "BitOasis", jurisdiction="AE")
_vasp(("wirex",), "wirex", "Wirex", category="payment_processor")
_vasp(("revolut",), "revolut", "Revolut", category="broker", jurisdiction="EU")
_vasp(("swissborg",), "swissborg", "SwissBorg", jurisdiction="CH")
_vasp(("bity",), "bity", "Bity", jurisdiction="CH")
_vasp(("coinsbank",), "coinsbank", "CoinsBank")
_vasp(("exmo",), "exmo", "EXMO")
_vasp(("yobit",), "yobit", "YoBit")
_vasp(("livecoin",), "livecoin", "Livecoin")
_vasp(("kuna",), "kuna", "Kuna", jurisdiction="UA")
_vasp(("wex",), "wex", "WEX")

# --- brokers / custodians / payment processors --------------------------------
_vasp(("robinhood",), "robinhood", "Robinhood", category="broker", jurisdiction="US")
_vasp(("etoro",), "etoro", "eToro", category="broker")
_vasp(("paxos", "itbit"), "paxos", "Paxos", category="custodian", jurisdiction="US")
_vasp(("bitgo",), "bitgo", "BitGo", category="custodian", jurisdiction="US")
_vasp(("fireblocks",), "fireblocks", "Fireblocks", category="custodian")
_vasp(("anchorage",), "anchorage", "Anchorage Digital", category="custodian", jurisdiction="US")
_vasp(("copper",), "copper", "Copper", category="custodian")
_vasp(("bitpay",), "bitpay", "BitPay", category="payment_processor", jurisdiction="US")
_vasp(("coinpayments",), "coinpayments", "CoinPayments", category="payment_processor")
_vasp(("moonpay",), "moonpay", "MoonPay", category="payment_processor")
_vasp(("simplex",), "simplex", "Simplex", category="payment_processor")
_vasp(("banxa",), "banxa", "Banxa", category="payment_processor")
_vasp(("transak",), "transak", "Transak", category="payment_processor")
_vasp(("ramp-network", "ramp"), "ramp", "Ramp Network", category="payment_processor")
_vasp(("mercuryo",), "mercuryo", "Mercuryo", category="payment_processor")
_vasp(("circle-internet-financial", "circle-account"), "circle", "Circle", category="issuer", jurisdiction="US")
_vasp(("tether-treasury",), "tether", "Tether Treasury", category="issuer")
_vasp(("cumberland",), "cumberland", "Cumberland", category="otc_desk", jurisdiction="US")
_vasp(("galaxy-digital",), "galaxydigital", "Galaxy Digital", category="otc_desk", jurisdiction="US")
_vasp(("wintermute",), "wintermute", "Wintermute", category="market_maker")
_vasp(("amber-group",), "ambergroup", "Amber Group", category="market_maker")
_vasp(("genesis-trading",), "genesistrading", "Genesis Trading", category="otc_desk")


#: keyword -> risk entity.
RISK_KEYWORDS: Dict[str, RiskDefinition] = {}


def _risk(
    keywords: Tuple[str, ...],
    entity_id: str,
    name: str,
    entity_type: str,
    category: Optional[str] = None,
) -> None:
    definition = RiskDefinition(entity_id, name, entity_type, category or entity_type)
    for keyword in keywords:
        RISK_KEYWORDS[keyword] = definition


# --- mixers -------------------------------------------------------------------
_risk(("tornado-cash", "tornado", "tornadocash"), "mixer_tornado", "Tornado Cash", ENTITY_MIXER)
_risk(("blender", "blender-io"), "mixer_blender", "Blender.io", ENTITY_MIXER)
_risk(("sinbad", "sinbad-io"), "mixer_sinbad", "Sinbad.io", ENTITY_MIXER)
_risk(("chipmixer",), "mixer_chipmixer", "ChipMixer", ENTITY_MIXER)
_risk(("wasabi",), "mixer_wasabi", "Wasabi Wallet coinjoin", ENTITY_MIXER)
_risk(("railgun",), "privacy_railgun", "Railgun privacy protocol", ENTITY_MIXER)
_risk(("mixer", "tumbler", "coinjoin"), "mixer_generic", "Mixer / tumbler service", ENTITY_MIXER)

# --- sanctions ----------------------------------------------------------------
_risk(("ofac", "sanction", "sanctioned", "sdn"), "ofac_labelled", "OFAC-sanctioned address (labelled)", ENTITY_SANCTIONED)
_risk(("lazarus", "north-korea", "dprk"), "dprk_lazarus", "DPRK / Lazarus Group attributed", ENTITY_SANCTIONED)
_risk(("garantex",), "garantex", "Garantex (sanctioned exchange)", ENTITY_SANCTIONED)
_risk(("suex",), "suex", "SUEX (sanctioned exchange)", ENTITY_SANCTIONED)
_risk(("chatex",), "chatex", "Chatex (sanctioned exchange)", ENTITY_SANCTIONED)
_risk(("hydra-market", "hydra"), "hydra_market", "Hydra Market (sanctioned darknet market)", ENTITY_SANCTIONED)

# --- criminal / high-risk services -------------------------------------------
_risk(("ransomware", "ryuk", "conti", "revil", "lockbit"), "ransomware", "Ransomware address", ENTITY_HIGH_RISK_SERVICE)
_risk(("darkweb", "darknet", "dark-market", "alphabay", "silkroad", "silk-road"), "darknet", "Darknet market", ENTITY_HIGH_RISK_SERVICE)
_risk(("phish-hack", "phishing", "phish"), "phishing", "Phishing address", ENTITY_HIGH_RISK_SERVICE)
_risk(("scam", "scammer", "fake-phishing", "fake_phishing"), "scam", "Reported scam address", ENTITY_HIGH_RISK_SERVICE)
_risk(("ponzi", "high-yield", "hyip"), "ponzi", "Ponzi / HYIP scheme", ENTITY_HIGH_RISK_SERVICE)
_risk(("heist", "exploit", "hack", "hacker", "hacked", "drainer", "rugpull", "rug-pull"), "exploit", "Reported exploit / heist address", ENTITY_HIGH_RISK_SERVICE)
_risk(("blocked", "blacklist", "blacklisted", "frozen"), "blocked", "Blocked / flagged address", ENTITY_HIGH_RISK_SERVICE)
_risk(("gambling", "casino", "betting", "dice", "lottery"), "gambling", "Gambling service", ENTITY_HIGH_RISK_SERVICE)
_risk(("fraud", "fraudulent"), "fraud", "Reported fraud address", ENTITY_HIGH_RISK_SERVICE)
_risk(("stolen", "stolen-funds"), "stolen_funds", "Stolen funds", ENTITY_HIGH_RISK_SERVICE)

#: Longest keywords first so "tornado-cash" wins over "tornado" and
#: "binance-us" over "binance".
_VASP_ORDER: List[str] = sorted(VASP_KEYWORDS, key=len, reverse=True)
_RISK_ORDER: List[str] = sorted(RISK_KEYWORDS, key=len, reverse=True)

#: Compiled matchers. ``[^a-z0-9]`` boundaries mean "binance" matches
#: "Binance 14", "binance-us", "Binance_Hot" but not "binancex".
_VASP_PATTERNS: List[Tuple[re.Pattern, VaspDefinition]] = [
    (re.compile(rf"(?:^|[^a-z0-9]){re.escape(k)}(?:$|[^a-z0-9])"), VASP_KEYWORDS[k])
    for k in _VASP_ORDER
]
_RISK_PATTERNS: List[Tuple[re.Pattern, RiskDefinition]] = [
    (re.compile(rf"(?:^|[^a-z0-9]){re.escape(k)}(?:$|[^a-z0-9])"), RISK_KEYWORDS[k])
    for k in _RISK_ORDER
]


def _haystacks(name: str, labels: Optional[List[str]] = None) -> List[str]:
    """Normalized strings to match against.

    CamelCase names from Blockscout ("TornadoCash_Eth_01") are split so the
    service token is separable, and underscores become separators.
    """
    candidates: List[str] = []
    for raw in [name or ""] + list(labels or []):
        text = str(raw).strip()
        if not text:
            continue
        spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
        candidates.append(text.lower())
        candidates.append(spaced.lower())
    return candidates


def classify_vasp(
    name: str = "", labels: Optional[List[str]] = None
) -> Optional[VaspDefinition]:
    """Return the recognised VASP for a public label, or None."""
    # An exact label slug match is the most reliable signal available.
    for label in labels or []:
        definition = VASP_KEYWORDS.get(str(label).strip().lower())
        if definition is not None:
            return definition
    for haystack in _haystacks(name, labels):
        for pattern, definition in _VASP_PATTERNS:
            if pattern.search(haystack):
                return definition
    return None


def classify_risk(
    name: str = "", labels: Optional[List[str]] = None
) -> Optional[RiskDefinition]:
    """Return the recognised risk entity for a public label, or None."""
    for label in labels or []:
        definition = RISK_KEYWORDS.get(str(label).strip().lower())
        if definition is not None:
            return definition
    for haystack in _haystacks(name, labels):
        for pattern, definition in _RISK_PATTERNS:
            if pattern.search(haystack):
                return definition
    return None


def classify(
    name: str = "", labels: Optional[List[str]] = None
) -> Optional[Tuple[str, object]]:
    """Classify a label as ``("vasp", VaspDefinition)`` or ``("risk", RiskDefinition)``.

    Risk is checked first: a "Binance hacker" label describes an attacker, not
    the exchange, and must never be attributed to Binance.
    """
    risk = classify_risk(name, labels)
    if risk is not None:
        return "risk", risk
    vasp = classify_vasp(name, labels)
    if vasp is not None:
        return "vasp", vasp
    return None


def coverage() -> Dict[str, int]:
    """Rule counts (reported by /api/v1/vasps so coverage is never overstated)."""
    return {
        "vasp_keywords": len(VASP_KEYWORDS),
        "distinct_vasps": len({d.vasp_id for d in VASP_KEYWORDS.values()}),
        "risk_keywords": len(RISK_KEYWORDS),
        "distinct_risk_entities": len({d.entity_id for d in RISK_KEYWORDS.values()}),
    }


__all__ = [
    "VaspDefinition",
    "RiskDefinition",
    "VASP_KEYWORDS",
    "RISK_KEYWORDS",
    "classify",
    "classify_vasp",
    "classify_risk",
    "coverage",
]
