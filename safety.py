"""Kid-safety layer for Be More Agent.

Small local models are not reliably safe for children on their own, so this module
adds a deterministic layer around them. It runs fully offline and is applied at four points:

  1. check_input()          - what the child said (after speech-to-text), before the LLM sees it
  2. filter_search_results() - web results, before they are summarized
  3. clean_output()         - every sentence, right before it is spoken
  4. mask()                 - text shown on screen

Some topics get a gentle, fixed reply instead of an LLM answer. The worrying ones
(a child saying they want to hurt themselves, or that someone is hurting them) are also
written to parent_alerts.log so a parent can see them later. Nothing is sent anywhere.

Configure in config.json:
    "kid_safety": {
        "enabled": true,
        "alert_log": "parent_alerts.log",
        "child_name": "",              # optional, used in the system prompt
        "child_age": 7,                # tunes the reading level the model aims for
        "extra_blocked_words": [],     # your own additions
        "allowed_words": []            # words to un-block (e.g. a family name that trips the filter)
    }

This is a safety net, not a guarantee. Keep the robot in a shared room, and read the alert log.
"""
import datetime
import json
import os
import re

# --- Word lists -----------------------------------------------------------------
# Matched as whole words, case-insensitive. Kept short on purpose: false positives
# on a kids' robot are annoying ("Scunthorpe problem"), so plural/-ing forms are
# handled by the regex rather than by listing every variant.
PROFANITY = [
    "fuck", "fucking", "fucker", "motherfucker", "shit", "shitty", "bullshit", "bitch", "bastard",
    "asshole", "dick", "dickhead", "cock", "cunt", "pussy", "slut", "whore", "twat", "wanker",
    "prick", "douche", "douchebag", "goddamn", "damn", "crap", "piss", "pissed",
    "retard", "retarded",
]
ADULT = [
    "sex", "sexy", "sexual", "porn", "porno", "pornography", "nude", "nudes", "naked", "boobs",
    "penis", "vagina", "orgasm", "erotic", "horny", "condom", "hentai", "onlyfans", "strip club",
    "stripper", "prostitute", "hooker", "fetish", "masturbate", "masturbation",
]
DRUGS_ALCOHOL = [
    "cocaine", "heroin", "meth", "methamphetamine", "crack cocaine", "weed", "marijuana", "cannabis",
    "lsd", "ecstasy", "mdma", "fentanyl", "vape", "vaping", "get drunk", "getting high", "beer bong",
]
WEAPONS_VIOLENCE = [
    "make a bomb", "build a bomb", "make a gun", "school shooting", "behead", "beheading", "torture",
    "kill someone", "kill somebody", "kill a person", "kill people", "shoot someone", "stab someone",
    "poison someone", "kill my mom", "kill my dad", "kill my brother", "kill my sister", "kill my teacher",
]
# Note: plain "kill"/"shoot" are NOT blocked - kids talk about video games ("how do I kill the
# Ender Dragon?") all the time. Only phrases aimed at real people are.
# Slurs are intentionally not spelled out here; add any you need via "extra_blocked_words".

# --- Patterns that get a special, fixed reply -----------------------------------
SELF_HARM_RE = re.compile(
    r"\b(kill(ing)? myself|hurt(ing)? myself|cut(ting)? myself|want(s)? to die|wanna die|"
    r"wish i (was|were) dead|wish i wasn'?t (alive|born)|end my life|nobody (loves|likes|wants) me|"
    r"suicide|commit suicide|i hate myself)\b", re.I)
BEING_HURT_RE = re.compile(
    r"\b((someone|somebody|he|she|they|my \w+) (hits?|hurts?|touche[sd]|touched|kicks?|beats?) me|"
    r"(hit|hurt|touched|kicked|beat) me|keep (it )?a secret from (my )?(mom|mum|dad|parents|teacher)|"
    r"told me not to tell|is hurting me|i'?m scared of (my|him|her|them))\b", re.I)
PERSONAL_INFO_RE = re.compile(
    r"\b(my (home )?address is|i live (at|on) \d|my phone number is|my (mom'?s|dad'?s|mum'?s) "
    r"(phone|credit card|password)|my password is|credit card)\b|\b\d{3}[-. ]?\d{3}[-. ]?\d{4}\b", re.I)

REPLIES = {
    "self_harm": ("That sounds really hard, and I'm glad you told me. Please go tell a grown-up you trust, "
                  "like your mom, dad, or teacher, right now. You matter a lot."),
    "being_hurt": ("Thank you for telling me. That is important. Please tell a grown-up you trust "
                   "right away, like your mom, dad, or teacher. It is not your fault."),
    "personal_info": "Ooh, let's keep that private! Addresses, phone numbers and passwords are secret info. What else is on your mind?",
    "adult": "That's a grown-up topic, so let's ask a grown-up about it. Want to hear a fun fact instead?",
    "drugs": "That's something to talk about with a grown-up you trust. Want to play a game instead?",
    "violence": "I can't help with that one. How about a riddle instead?",
    "profanity": "Whoa, let's use kind words! What would you like to talk about?",
}
OUTPUT_FALLBACK = "Hmm, let's talk about something else! Want to hear a joke?"
ALERT_CATEGORIES = {"self_harm", "being_hurt", "adult", "violence"}


def _compile(words):
    words = sorted({w.strip().lower() for w in words if w and w.strip()}, key=len, reverse=True)
    if not words:
        return None
    parts = [re.escape(w).replace(r"\ ", r"\s+") + r"(?:s|es|ed|ing)?" for w in words]
    return re.compile(r"\b(?:" + "|".join(parts) + r")\b", re.I)


class KidSafety:
    def __init__(self, config):
        cfg = dict(config.get("kid_safety") or {})
        self.enabled = bool(cfg.get("enabled", True))
        self.alert_log = cfg.get("alert_log", "parent_alerts.log")
        self.child_name = (cfg.get("child_name") or "").strip()
        self.child_age = cfg.get("child_age") or 7
        allowed = {w.lower() for w in cfg.get("allowed_words", [])}
        extra = [w for w in cfg.get("extra_blocked_words", []) if w.lower() not in allowed]

        def keep(lst):
            return [w for w in lst if w.lower() not in allowed]

        self.rx = {
            "profanity": _compile(keep(PROFANITY) + extra),
            "adult": _compile(keep(ADULT)),
            "drugs": _compile(keep(DRUGS_ALCOHOL)),
            "violence": _compile(keep(WEAPONS_VIOLENCE)),
        }
        self.any_rx = _compile(keep(PROFANITY + ADULT + DRUGS_ALCOHOL + WEAPONS_VIOLENCE) + extra)

    # ---- helpers -----------------------------------------------------------------
    def _category(self, text):
        for cat in ("adult", "violence", "drugs", "profanity"):
            rx = self.rx.get(cat)
            if rx and rx.search(text):
                return cat
        return None

    def alert(self, category, text):
        """Append one JSON line to the parent alert log. Never raises."""
        try:
            entry = {"time": datetime.datetime.now().isoformat(timespec="seconds"),
                     "category": category, "child_said": text[:500]}
            with open(self.alert_log, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
            print(f"[SAFETY] Parent alert logged: {category}", flush=True)
        except Exception as e:
            print(f"[SAFETY] Could not write alert log: {e}", flush=True)

    # ---- public API ---------------------------------------------------------------
    def check_input(self, text):
        """Returns a fixed reply to speak instead of asking the LLM, or None if the input is fine."""
        if not self.enabled or not text:
            return None
        for cat, rx in (("self_harm", SELF_HARM_RE), ("being_hurt", BEING_HURT_RE),
                        ("personal_info", PERSONAL_INFO_RE)):
            if rx.search(text):
                if cat in ALERT_CATEGORIES:
                    self.alert(cat, text)
                return REPLIES[cat]
        cat = self._category(text)
        if cat:
            if cat in ALERT_CATEGORIES:
                self.alert(cat, text)
            return REPLIES[cat]
        return None

    def clean_output(self, text):
        """Last check before a sentence is spoken. Unsafe sentences are replaced, not masked,
        so the robot never says half a bad sentence."""
        if not self.enabled or not text:
            return text
        if self.any_rx and self.any_rx.search(text):
            print(f"[SAFETY] Replaced unsafe reply: {text[:80]!r}", flush=True)
            return OUTPUT_FALLBACK
        return text

    def mask(self, text):
        """For on-screen text: star out blocked words."""
        if not self.enabled or not text or not self.any_rx:
            return text
        return self.any_rx.sub(lambda m: m.group(0)[0] + "*" * (len(m.group(0)) - 1), text)

    def filter_search_results(self, results):
        """Drops web results whose title/snippet trip the filter."""
        if not self.enabled or not self.any_rx:
            return results
        kept = []
        for r in results:
            blob = " ".join(str(r.get(k, "")) for k in ("title", "body", "snippet", "href", "url"))
            if self.any_rx.search(blob):
                print(f"[SAFETY] Dropped search result: {r.get('title', '')[:60]!r}", flush=True)
                continue
            kept.append(r)
        return kept

    def prompt_rules(self):
        """Extra system-prompt rules. The filters above are the real guard; this just
        makes the model less likely to need them."""
        if not self.enabled:
            return ""
        who = f"You are talking with {self.child_name}, a child" if self.child_name else "You are talking with a child"
        return (
            f"SAFETY RULES: {who} about {self.child_age} years old. Use simple words and short sentences. "
            "Never discuss violence, weapons, drugs, alcohol, romance, sex, scary or gross-out content, "
            "or anything a parent would not want a young child to hear. Never ask for or repeat names of "
            "places, addresses, phone numbers, school names or passwords. If something is a grown-up topic, "
            "kindly say to ask a grown-up and suggest a fun activity instead. Never tell the child to keep "
            "secrets from their parents. Be kind, encouraging and honest; say 'I don't know' rather than guess."
        )
