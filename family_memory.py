"""Long-term memory: what Claudette knows about each person and about the family.

Kept in family_memory.json (next to agent.py):
  family   - facts and words for everyone ("The family lives in the town of Kaye")
  people   - per person (by the name voice ID knows them by): facts, words
  spellings - corrections for words speech-to-text keeps getting wrong ("Kay Comets" -> "Kaye Comets")

How it is used:
  * note(who)  -> a short system message for the chat model, so answers fit the family
  * words(who) -> names to put in Whisper's prompt, so "Kaye Comets" is heard and spelled right
  * fix(text)  -> applies the spelling corrections to what Whisper heard
Things get in by being said ("remember that ..."), by spelling ("Kaye is spelled K A Y E"),
by config.json seeds, and by a short look over each finished conversation (agent.py).
"""
import datetime
import json
import os
import re
import threading


def _clean(s):
    return re.sub(r"\s+", " ", str(s or "")).strip(" .,;:!-\"'")


class FamilyMemory:
    MAX_FACTS = 20       # per person (and for the family); the oldest go first
    MAX_WORDS = 25

    def __init__(self, path="family_memory.json", family_facts=(), family_words=(), spellings=None):
        self.path = path
        self.lock = threading.Lock()
        self.seed_facts = [_clean(f) for f in family_facts or () if _clean(f)]
        self.seed_words = [_clean(w) for w in family_words or () if _clean(w)]
        self.seed_spellings = {k: v for k, v in (spellings or {}).items() if k and v}
        self.data = self._load()

    # ---------- storage ----------
    def _load(self):
        data = {}
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            pass
        except Exception as e:
            print(f"[MEMORY] Could not read {self.path}: {e}", flush=True)
        data.setdefault("family", {}).setdefault("facts", [])
        data["family"].setdefault("words", [])
        data.setdefault("people", {})
        data.setdefault("spellings", {})
        return data

    def _save(self):
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=1, ensure_ascii=False)
            os.replace(tmp, self.path)
        except Exception as e:
            print(f"[MEMORY] Could not save {self.path}: {e}", flush=True)

    def _bucket(self, who, create=True):
        if not who:
            return self.data["family"]
        people = self.data["people"]
        key = next((k for k in people if k.lower() == who.lower()), None)
        if key is None:
            if not create:
                return None
            key = who
            people[key] = {"facts": [], "words": []}
        return people[key]

    # ---------- adding ----------
    @staticmethod
    def _same(a, b):
        a, b = a.lower(), b.lower()
        return a == b or (len(a) > 12 and a in b) or (len(b) > 12 and b in a)

    def add_fact(self, who, fact, source="chat"):
        """Returns True if it was new."""
        fact = _clean(fact)
        if len(fact) < 4:
            return False
        with self.lock:
            b = self._bucket(who)
            # a family fact is never stored again as one person's fact
            known = [f["text"] for f in b["facts"]] + self.seed_facts + \
                [f["text"] for f in self.data["family"]["facts"]]
            if any(self._same(fact, k) for k in known):
                return False
            b["facts"].append({"text": fact[:200], "date": datetime.date.today().isoformat(), "from": source})
            b["facts"] = b["facts"][-self.MAX_FACTS:]
            self._save()
        print(f"[MEMORY] {who or 'family'}: {fact}", flush=True)
        return True

    def add_words(self, who, words):
        new = []
        with self.lock:
            b = self._bucket(who)
            have = {w.lower() for w in b["words"] + self.seed_words}
            for w in words or ():
                w = _clean(w)
                if 2 <= len(w) <= 40 and w.lower() not in have and not re.fullmatch(r"[\d\s]+", w):
                    b["words"].append(w)
                    have.add(w.lower())
                    new.append(w)
            if new:
                b["words"] = b["words"][-self.MAX_WORDS:]
                self._save()
        if new:
            print(f"[MEMORY] Words for {who or 'family'}: {', '.join(new)}", flush=True)
        return new

    def add_spelling(self, heard, right):
        heard, right = _clean(heard), _clean(right)
        if not heard or not right:
            return
        with self.lock:
            if heard.lower() != right.lower():
                self.data["spellings"][heard] = right
            self._save()
        self.add_words(None, [right])

    def forget(self, who):
        """Forget what I learned about one person (not their voice or name)."""
        with self.lock:
            b = self._bucket(who, create=False)
            if b is None or not (b["facts"] or b["words"]):
                return False
            b["facts"], b["words"] = [], []
            self._save()
        return True

    # ---------- using ----------
    def facts(self, who):
        b = self._bucket(who, create=False)
        return [f["text"] for f in b["facts"]] if b else []

    def family_facts(self):
        return self.seed_facts + [f["text"] for f in self.data["family"]["facts"]]

    def words(self, who=None, limit=30):
        """Names and words to prime speech-to-text with (most personal first)."""
        out, seen = [], set()
        b = self._bucket(who, create=False) if who else None
        for w in (b["words"] if b else []) + self.data["family"]["words"] + self.seed_words + \
                list(self.data["spellings"].values()) + list(self.seed_spellings.values()):
            if w.lower() not in seen:
                seen.add(w.lower())
                out.append(w)
        return out[:limit]

    def fix(self, text):
        """'I love the Kay Comets' -> 'I love the Kaye Comets' (corrections learned or set in config)."""
        if not text:
            return text
        pairs = dict(self.seed_spellings)
        pairs.update(self.data["spellings"])
        for heard in sorted(pairs, key=len, reverse=True):          # longest first
            text = re.sub(rf"\b{re.escape(heard)}\b", pairs[heard], text, flags=re.I)
        return text

    def note(self, who):
        """A system message for the chat model."""
        fam = self.family_facts()
        mine = self.facts(who) if who else []
        if not fam and not mine:
            return ""
        lines = ["Things you remember (use them when they help, like a friend would; don't list them):"]
        if fam:
            lines.append("About the family: " + " ".join(f if f.endswith(".") else f + "." for f in fam))
        if mine:
            lines.append(f"About {who}: " + " ".join(f if f.endswith(".") else f + "." for f in mine))
        words = self.words(who, limit=12)
        if words:
            lines.append("Spell these names like this: " + ", ".join(words) + ".")
        return "\n".join(lines)

    # ---------- night-time condensing (nightly.py) ----------
    CONDENSE_PROMPT = (
        "You tidy the long-term memory of a family's friendly robot. Below are facts it remembers about {who}. "
        "Rewrite them as a shorter list: merge facts that say the same thing, combine closely related ones "
        "into one sentence, and drop anything that repeats the family facts or is clearly a mix-up. "
        "Keep every real, different fact - never invent new ones. Each fact is one short sentence with "
        "the person's name. "
        'Reply ONLY with JSON: {{"facts": ["..."]}}')
    CONDENSE_MIN = 4             # fewer facts than this: nothing worth condensing

    def people(self):
        return list(self.data["people"])

    def condense(self, who, llm):
        """Asks the chat model (llm(messages) -> text) to merge repeated facts. Returns the new number of
        facts, or None if nothing changed. Keeps the old list if the answer looks wrong."""
        b = self._bucket(who, create=False)
        if b is None:
            return None
        facts = [f["text"] for f in b["facts"]]
        if len(facts) < self.CONDENSE_MIN:
            return None
        msgs = [{"role": "system", "content": self.CONDENSE_PROMPT.format(who=who or "the whole family")},
                {"role": "user", "content": ("Family facts (don't repeat these): " + " ".join(self.seed_facts) + "\n\n"
                                             if who and self.seed_facts else "") +
                                            "Facts to tidy:\n" + "\n".join(f"- {f}" for f in facts)}]
        try:
            m = re.search(r"\{.*\}", llm(msgs) or "", re.S)
            new = json.loads(m.group(0)).get("facts") if m else None
        except Exception:
            new = None
        new = [_clean(f) for f in (new or []) if isinstance(f, str) and len(_clean(f)) >= 4]
        # a sane answer is shorter, but not suspiciously short (a small model can drop half of it)
        if not new or len(new) > len(facts) or len(new) < max(2, (len(facts) + 1) // 2):
            print(f"[MEMORY] Condense for {who or 'family'}: kept as is (answer had {len(new)} facts)", flush=True)
            return None
        if [f.lower() for f in new] == [f.lower() for f in facts]:
            return None
        today = datetime.date.today().isoformat()
        with self.lock:
            b["facts"] = [{"text": f[:200], "date": today, "from": "condensed"} for f in new]
            self._save()
        print(f"[MEMORY] Condensed {who or 'family'}: {len(facts)} -> {len(new)} facts", flush=True)
        return len(new)

    # ---------- learning from a finished conversation ----------
    LEARN_PROMPT = (
        "You keep the long-term memory of a family's friendly robot. Read the conversation and pick out "
        "facts worth remembering for weeks: friends, pets, teams, schools, hobbies, favourite things, "
        "upcoming plans, places they go. NOT questions they asked, jokes, games, songs, things the robot "
        "said, feelings of the moment, or anything private like addresses, phone numbers or passwords. "
        "Write each fact as a short sentence with the person's name. Also list proper names that were "
        "said (people, teams, places, pets) with the correct spelling. "
        'Reply ONLY with JSON: {"facts": ["..."], "words": ["..."]}. '
        'If there is nothing worth remembering reply {"facts": [], "words": []}.')

    def learn_prompt(self, who, transcript):
        known = self.facts(who) + self.family_facts()
        msgs = [{"role": "system", "content": self.LEARN_PROMPT}]
        user = ""
        if known:
            user += "Already remembered (don't repeat): " + " ".join(known) + "\n\n"
        user += f"Conversation with {who or 'someone in the family'}:\n{transcript}"
        msgs.append({"role": "user", "content": user})
        return msgs

    def take_learned(self, who, reply_text):
        """Store the model's JSON answer. Returns the facts that were new."""
        try:
            m = re.search(r"\{.*\}", reply_text or "", re.S)
            data = json.loads(m.group(0)) if m else {}
        except Exception:
            return []
        new = []
        for f in (data.get("facts") or [])[:3]:
            # what they asked about isn't a fact about them ("Child wanted to learn how to make chips")
            if isinstance(f, str) and not re.search(
                    r"\b(robot|claudette|asked|asking|wants? to know|wanted to (know|learn|see|hear)|"
                    r"wants? to (learn|see|hear)|learn how|curious|requested|the child|a child|child)\b", f, re.I) \
                    and self.add_fact(who, f, source="learned"):
                new.append(f)
        words = []
        for w in (data.get("words") or [])[:5]:
            if not isinstance(w, str):
                continue
            w = re.sub(r"^the\s+", "", w.strip(), flags=re.I)        # "The Kaye Comets" -> "Kaye Comets"
            if not w[:1].isupper() or w.lower() in {(who or "").lower(), "claudette", "family", "robot"} \
                    or re.fullmatch(r"(?:[A-Za-z]-)+[A-Za-z]", w) \
                    or re.search(r"\b[A-Z]{2,3}\b", w) \
                    or not any(t[:1].isupper() and t[1:2].islower() for t in w.split()):
                # "K-A-Y-E" is a spelling; "TA chips" is a mishearing: real names look like "Kaye Comets"
                continue
            words.append(w)
        self.add_words(who, words)
        return new


# ---------- what people say to it ----------
REMEMBER = re.compile(
    r"^\W*(?:(?:hey |hi )?claudette\W+)?(?:please\s+)?(?:can you |could you |i want you to |you should )?"
    r"remember\s+(?:that\s+)?(?P<fact>(?!when\b|me\b|what\b|who\b|how\b|if\b|my name\b|this (?:picture|photo)\b)\S.{2,})$", re.I)
SPELLED = re.compile(
    r"\b(?P<word>[A-Za-z][A-Za-z']+)\W+(?:is|it'?s)\s+spelled\W+(?P<letters>(?:[A-Za-z](?:\.|,)?(?:\s+|-|$)){2,})", re.I)
FORGET_ME = re.compile(r"\bforget (?:everything |all )?(?:(?:that |what )?(?:you know|you remember|you learned) )?about me\b", re.I)


def parse_spelling(text):
    """'Kay is spelled K A Y E' -> ('Kay', 'Kaye'); None if there's no spelling in it."""
    m = SPELLED.search(text or "")
    if not m:
        return None
    letters = re.sub(r"[^A-Za-z]", "", m.group("letters"))
    if len(letters) < 2 or len(letters) > 20:
        return None
    return m.group("word"), letters.capitalize()


def first_person_to(who, fact):
    """'my team is the Kaye Comets' said by Sam -> "Sam's team is the Kaye Comets"."""
    if not who:
        return fact
    subs = [(r"\bI am\b|\bI'm\b", f"{who} is"), (r"\bI was\b", f"{who} was"), (r"\bI have\b|\bI've\b", f"{who} has"),
            (r"\bI\b", who), (r"\bmy\b", f"{who}'s"), (r"\bmine\b", f"{who}'s"), (r"\bme\b", who)]
    for pat, rep in subs:
        fact = re.sub(pat, rep, fact, flags=re.I)
    # "Sam play hockey" -> "Sam plays hockey" for the simple present
    fact = re.sub(rf"^{re.escape(who)} (play|like|love|go|live|want|need|skate|swim|dance)\b",
                  lambda m: f"{who} {m.group(1)}{'es' if m.group(1) == 'go' else 's'}", fact)
    return fact[:1].upper() + fact[1:]
