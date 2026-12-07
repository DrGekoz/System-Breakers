"""Story-driven action -> one-shot SFX detection for Deleted Reddit Stories.

The sound plan only ever fired on AUTHOR-WRITTEN cues (brackets/asterisks) plus
whatever the planner LLM thought of. First-person narration such as:

    "I walked down the hall and opened the door, then sat in the chair."

contains three obvious foley moments that produced no sound at all, because
nothing in the prose is bracketed. This module adds the missing layer: a
deterministic action detector that maps narrated physical actions onto one-shot
sound effects and anchors each one to the EXACT spoken word, so the effect fires
the moment TTS reads it.

Design rules (all enforced here, not downstream):

* Detection runs on NARRATION only. Matches inside a bracketed/asterisked meta
  span are skipped (that span is either already a sound, or it is stripped from
  the spoken text - either way the anchor would not exist), and matches inside
  quotation marks are skipped (characters speak; they do not get foley).
* Negated actions are skipped ("I didn't open the door", "he never knocked").
* One action per paragraph, so a foley-dense paragraph never stacks.
* Prompts are resolved against the story CONTEXT (surface type, door type,
  vehicle, room), so the same action gets the right variant per story.
* Cached SFX are preferred: a prompt that already exists in
  cache/sfx_library/index.json costs nothing, and any genuinely new prompt is
  generated once by the sound stage and reused from then on.
"""
from __future__ import annotations

import re

# --------------------------------------------------------------------------
# Context: resolved once per story from its full text.
# --------------------------------------------------------------------------

_SURFACE_RULES = [
    (r"\bgravel|driveway|shingle|crushed rock\b", "gravel"),
    (r"\bcarpet|rug\b|hallway runner", "carpet"),
    (r"\bsnow\b|blizzard|slush", "snow"),
    (r"\btile[sd]?\b|linoleum|lino\b|concrete floor", "tile"),
    (r"\bfloorboard|hardwood|wooden floor|floorboards|boards creak", "hardwood"),
    (r"\bstairs?\b|staircase|stairwell|steps\b", "stairs"),
    (r"\bporch|deck|veranda\b", "wood porch"),
]

_DOOR_RULES = [
    (r"\bwooden door|old door|farmhouse|cabin|cellar|basement|attic|shack\b", "old wooden"),
    (r"\bcar door|truck door|vehicle door|driver'?s door\b", "car"),
    (r"\bchurch|chapel|cathedral|vestry\b", "heavy wooden"),
    (r"\bhospital|clinic|ward|surgery\b", "institutional"),
    (r"\bapartment|condo|unit\b|\bflat\b", "apartment"),
]

_CAR_RULES = r"\bcar|truck|van|vehicle|truckbed|pickup|sedan|taxi\b"
_SCHOOL_RULES = r"\bschool|classroom|hallway|locker|dorm\b"
_HOSPITAL_RULES = r"\bhospital|clinic|ward|nurse|surgeon|patient|surgery\b"
_FOREST_RULES = r"\bforest|woods|trail|hike|camp\b|wilderness"
_CITY_RULES = r"\bcity|street|downtown|apartment|neighbou?r\b"
_HOUSE_RULES = r"\bhouse|home|kitchen|living room|bedroom|hallway\b"


def story_context(paragraphs: list[str]) -> dict:
    """Derive reusable context flags from the whole story text."""
    joined = " ".join(paragraphs).casefold()

    def first(rules, default):
        for rx, value in rules:
            if re.search(rx, joined):
                return value
        return default

    flags = {
        "surface": first(_SURFACE_RULES, "hardwood"),
        "door": first(_DOOR_RULES, "interior"),
        "car": bool(re.search(_CAR_RULES, joined)),
        "school": bool(re.search(_SCHOOL_RULES, joined)),
        "hospital": bool(re.search(_HOSPITAL_RULES, joined)),
        "forest": bool(re.search(_FOREST_RULES, joined)),
        "city": bool(re.search(_CITY_RULES, joined)),
        "house": bool(re.search(_HOUSE_RULES, joined)),
    }
    return flags


def _footstep_prompt(ctx: dict) -> str:
    return {
        "gravel": "faint footsteps on gravel",
        "carpet": "heavy footsteps on carpet",
        "snow": "footsteps on crisp snow",
        "tile": "wet footsteps on tile",
        "hardwood": "bare footsteps on hardwood",
        "stairs": "stairs creaking under slow footsteps",
        "wood porch": "footsteps on a creaking wood porch",
    }.get(ctx.get("surface"), "footsteps approaching")


def _door_open_prompt(ctx: dict) -> str:
    return {
        "old wooden": "old wooden door creaking open slowly",
        "car": "car door opening",
        "heavy wooden": "old wooden door slowly creaking open",
        "institutional": "door opening",
        "apartment": "door opening",
        "interior": "door opening",
    }.get(ctx.get("door"), "door opening")


def _door_close_prompt(ctx: dict) -> str:
    return {
        "old wooden": "old wooden door closing with a heavy latch",
        "car": "car door closing",
        "heavy wooden": "door closing",
        "institutional": "door closing",
        "apartment": "door closing",
        "interior": "door closing",
    }.get(ctx.get("door"), "door closing")


def _door_slam_prompt(ctx: dict) -> str:
    return "car door closing" if ctx.get("door") == "car" else "door slamming"


def _knock_prompt(ctx: dict) -> str:
    if ctx.get("door") in ("old wooden", "heavy wooden"):
        return "knock on a wooden door"
    return "knock on a door"


def _phone_prompt(ctx: dict) -> str:
    return "loud phone call ringing" if ctx.get("house") else "telephone ringing once in an empty room"


# --------------------------------------------------------------------------
# Rules. Each entry: (name, regex, prompt, anchor_group).
# `anchor_group` names the capture used as the spoken anchor; 0 means the whole
# match. Anchors must be short (<= 6 words) and appear verbatim in the prose.
# Order = priority when several actions share a paragraph.
# --------------------------------------------------------------------------

_ACTOR = r"(?:i|he|she|they|we|you|it)"

_DOOR_ADJ = (r"(?:(?:old|wooden|heavy|iron|metal|front|back|screen|glass|sliding|"
             r"creaking|squeaky|rusted|rusty|big|small|double|storm|carved|painted)\s+){0,2}")

_ACTION_RULES: list[tuple[str, str, object, int]] = [
    # --- movement -----------------------------------------------------------
    ("footsteps",
     rf"\b{_ACTOR}\s+(walked|walk|walking|steps?ped|stepping|strode|marched|hurried|crept|creeping|tiptoed|tiptoes|wandered|stumbled|approached|hastened|shuffled|trudged)\b",
     _footstep_prompt, 1),
    ("ran",
     rf"\b{_ACTOR}\s+(ran|run|running|rushed|sprinted|bolted|dashed|fled|scrambled)\b",
     _footstep_prompt, 1),
    # --- doors -------------------------------------------------------------
    ("door_open",
     r"\b(opened|opens|opening|pushed open|pulled open|unlatched|unlocked and opened)\s+(?:the|a|an|his|her|their|my|our|its)?\s*" + _DOOR_ADJ + r"(door|gate|screen door|front door|back door)\b",
     _door_open_prompt, 0),
    ("door_close",
     r"\b(closed|closes|closing|shut|shuts|shutting|pulled shut|eased shut)\s+(?:the|a|an|his|her|their|my|our|its)?\s*" + _DOOR_ADJ + r"(door|gate|screen door|front door|back door)\b",
     _door_close_prompt, 0),
    ("door_slam",
     r"\b(slammed|slams|slamming|banged shut|slammed shut)\b",
     _door_slam_prompt, 0),
    ("door_creak",
     r"\b(door|gate|screen door)\s+(creaked|creaks|creaking|groaned|groans|squeaked|squeaks)\b",
     "old wooden door creaking open slowly", 0),
    ("hinge_squeak",
     r"\b(hinge[s]?|hinges)\s+(squeaked|squeaks|squeaking|groaned|whined)\b",
     "rusty door hinge squeaking", 0),
    ("knock",
     r"\b{actor}\s+(knocked|knocks|knocking|rapped|raps|tapped|taps|pounded|pounds|hammered)\b".format(actor=_ACTOR),
     _knock_prompt, 1),
    ("door_lock",
     r"\b(locked|unlocked|lock|unlock)\s+(?:the|a|an|his|her|their|my|our|its)?\s*(door|deadbolt|lock)\b",
     "lock clicking open", 0),
    ("doorbell",
     r"\b(doorbell|bell)\s+(rang|rings|ringing|chimed|chimes|buzzed)\b",
     "doorbell ringing twice", 0),
    # --- furniture / posture ------------------------------------------------
    ("chair",
     r"\b(sat|sit|sits|sitting|seated|lowered myself|dropped into)\b(?=[^.!?]{0,40}\b(chair|seat|stool|bench|sofa|couch|armchair)\b)",
     "chair scraping and a sigh", 1),
    ("chair_scrape",
     r"\b(chair|stool|bench)\s+(scraped|scrapes|scraping|squeaked|squeaks|squealed)\b",
     "wooden chair scraping on floor", 0),
    ("floorboard",
     r"\b(floorboard[s]?|floor|boards?)\s+(creaked|creaks|creaking|groaned|groans|squeaked|squeaks)\b",
     "floorboard creaking underfoot", 0),
    ("stairs",
     r"\b(stairs|staircase|steps)\s+(creaked|creaks|creaking|groaned|squeaked)\b",
     "stairs creaking under slow footsteps", 0),
    ("bed",
     r"\b(bed|mattress|springs)\s+(creaked|creaks|creaking|squeaked|groaned)\b",
     "bed springs creaking", 0),
    # --- switches / appliances ---------------------------------------------
    ("light_switch",
     r"\b(flicked|flipped|hit|found|turned on|turned off|switched)\s+(?:the|a|an)?\s*(light switch|lamp|lights?|switch)\b",
     "light switch clicking on", 0),
    ("alarm",
     r"\b(alarm|phone alarm)\s+(went off|goes off|blared|blares|ringing|rang|sounded|beeped)\b",
     "loud digital alarm beeping", 0),
    ("phone_ring",
     r"\b(phone|telephone|mobile|cell)\s+(rang|rings|ringing|buzzed|vibrated|chimed)\b",
     _phone_prompt, 0),
    ("fridge",
     r"\b(fridge|freezer|refrigerator)\s+(hummed|hums|kicked in|rattled)\b",
     "an old refrigerator humming in the next room", 0),
    ("tap",
     r"\b(tap|faucet|shower)\s+(?:was|is|kept|had been|had)\s*(dripped|dripping|drips|running|ran|leaking|leaked|squeaked|turned on)\b|\b(tap|faucet|shower)\s+(dripped|dripping|drips|ran|running|leaked|leaking|squeaked|turned on)\b|\b(turned on|ran|left)\s+(?:the|a)?\s*(tap|faucet|shower)\b",
     "water drop", 0),
    ("drip",
     r"\b(drip|drips|dripped|dripping|dribble|dribbling|trickle|trickling|leak|leaks|leaking|leaked)\b",
     "water drop", 0),
    ("window",
     r"\b(raised|slid|sliding|opened|forced|shoved)\s+(?:the|a|an)?\s*(window|sash)\b",
     "window sliding open", 0),
    # --- objects / hands ----------------------------------------------------
    ("book",
     r"\b(book|journal|diary|notebook|pages?)\s+(opened|opening|turned|turning|flipped|rustled)\b|\b(opened|turning)\s+(?:the|a|an)?\s*(book|journal|diary|notebook)\b",
     "book opening and pages turning", 0),
    ("paper",
     r"\b(paper|letter|note|envelope|page|document)s?\s+(rustled|rustling|crinkled|torn|ripped|slid|sliding)\b|\b(ripped|tore|torn)\s+(?:the|a|an)?\s*(paper|letter|note)\b",
     "paper rustling and a soft laugh", 0),
    ("keys",
     r"\b(keys|keyring)\s+(jingled|jingling|rattled|clinked|clinked together)\b|\b(jingled|pulled out)\s+(?:my|his|her|the)?\s*keys\b",
     "keys jingling softly", 0),
    ("glass_break",
     r"\b(glass|window|mirror|bottle|vase|jar)\s+(shattered|shatters|shattering|broke|breaks|breaking|smashed|smash|cracked)\b|\b(shattered|smashed|broke)\s+(?:the|a|an)?\s*(glass|window|mirror|bottle|vase|jar)\b",
     "glass breaking", 0),
    ("bottle",
     r"\b(bottle|glass|cup|mug|jar|can)\s+(clinked|clinking|clanked|slammed down|set down|placed on)\b",
     "glass bottle slamming", 0),
    ("zipper",
     r"\b(zipped|zipper|zipping|unzipped)\b",
     "zipper being pulled closed", 1),
    ("drawer",
     r"\b(drawer|drawers|cabinet|cupboard|hutch)\s+(opened|opening|closed|closing|slid|sliding|shut)\b|\b(opened|pulled open|closed)\s+(?:the|a|an)?\s*(drawer|cabinet|cupboard)\b",
     "drawer sliding open", 0),
    ("match",
     r"\b(match|matchstick|lighter)\s+(struck|strikes|striking|flicked|lit|clicked)\b|\b(struck|flicked|lit)\s+(?:a|the)\s*(match|lighter)\b",
     "match strike", 0),
    ("candle",
     r"\b(blew out|blowing out|snuffed out)\s+(?:the|a|an)?\s*(candle|lantern|match|lamp)\b",
     "blowing out a candle", 0),
    ("writing",
     r"\b(pen|pencil)\s+(scratched|scratches|scribbled|moved across)\b|\b(wrote|writing|scribbled)\s+(?:in|on)\s+(?:my|his|her|the)?\s*(notebook|journal|pad|paper)\b",
     "a pen scratching on paper", 0),
    ("typing",
     r"\b(typed|typing|type|hammered)\s+(?:on|at|into)?\s*(?:the|my|his|her)?\s*(keyboard|laptop|computer)\b",
     "keys typing on a keyboard", 0),
    # --- weapons / violence ------------------------------------------------
    ("gun_cock",
     r"\b(cocked|chambered|racked|pulled the slide|readied)\s+(?:the|a|an|his|her|my)?\s*(gun|pistol|revolver|rifle|shotgun|weapon)\b|\b(gun|pistol|revolver|rifle|shotgun)\s+(cocked|clicked)\b",
     "gun cocking", 0),
    ("gun_draw",
     r"\b(drew|drawing|drew out|pulled|pulling|produced)\s+(?:the|a|an|his|her|my)?\s*(gun|pistol|revolver|rifle|shotgun|knife)\b",
     "gun being drawn from waistband", 0),
    ("gunshot",
     r"\b(gunshot[s]?|gunfire|fired|fire|shots?)\b(?=[^.!?]{0,40}\b(gun|pistol|rifle|shotgun|weapon|round|bullet)\b)|\b(fired|shot)\s+(?:the|a|an|his|her|my)?\s*(gun|pistol|rifle|shotgun|weapon)\b",
     "gunshot fired in the distance", 0),
    ("handcuffs",
     r"\b(handcuffs?|cuffs)\s+(clicked|snapped|closed|tightened|ratcheted)\b|\b(handcuffed|cuffed)\s+(?:him|her|me|them)\b",
     "handcuffs clicking shut", 0),
    ("body_fall",
     r"\b(body|he|she|it)\s+(hit|hits|thudded onto|collapsed onto|slumped onto)\s+(?:the|a|an)?\s*(floor|ground|deck|concrete)\b",
     "a body hitting the floor", 0),
    ("drag",
     r"\b(dragged|dragging|hauled|hauling|pulled)\s+(?:the|a|an|his|her|my)?\s*(body|bag|box|crate|suitcase|tarp)\b",
     "something heavy dragging across floorboards", 0),
    # --- vehicles ----------------------------------------------------------
    ("car_door",
     r"\b(car|truck|van|cab)\s+door\s+(opened|closed|shut|slammed)\b|\b(opened|closed|shut|slammed)\s+(?:the|a|an|his|her|my)?\s*(car|truck|van)\s+door\b",
     "car door opening", 0),
    ("engine",
     r"\b(engine|motor|ignition|car|truck)\s+(started|starts|roared|revved|sputtered|died|coughed|idled|pulled away)\b|\b(started|turned on|fired up)\s+(?:the|a|an|my|his|her)?\s*(engine|car|truck|van|motor)\b",
     "a car engine starting and revving once", 0),
    ("tyres",
     r"\b(tyres?|tires?)\s+(screeched|squealed|spun|skidded)\b",
     "car tyres screeching on asphalt", 0),
    ("seatbelt",
     r"\b(seatbelt|seat belt)\s+(clicked|snapped|tightened|buckled)\b|\b(buckled|fastened)\s+(?:my|his|her|the)?\s*(seatbelt|seat belt)\b",
     "a seatbelt clicking", 0),
    # --- body / state ------------------------------------------------------
    ("heart",
     r"\b(heart)\s+(pounded|pounding|thumped|thumping|hammered|raced|racing|slammed)\b",
     "heart thumping loudly", 0),
    ("breath",
     r"\b(breath(?:ing|ed)?|exhale[sd]?|inhale[sd]?)\s+(was|were|came|caught|hitched|shuddered|rasped)\b|\b(heaved|drew|took)\s+(?:a|one)\s+(deep|sharp|shuddering|ragged)?\s*breath\b",
     "heavy slow breathing in the dark", 0),
    ("vomit",
     r"\b(vomit(?:ed|ing)?|threw up|puked|retched)\b",
     "violent vomiting", 1),
    ("cough",
     r"\b(coughed|coughing|hacked|spluttered)\b",
     "a wet cough in a quiet room", 1),
    ("intimacy",
     r"\b(kissed|kissing|undressed|undressing|climbed on top|moaned)\b",
     "intimacy sounds muffled", 1),
    # --- outdoor / environment --------------------------------------------
    ("branch_snap",
     r"\b(branch|twig|tree limb)\s+(snapped|snaps|snapping|cracked)\b",
     "a branch snapping and leaves rustling", 0),
    ("leaves",
     r"\b(leaves|undergrowth)\s+(rustled|rustling|crunched|crunching)\b",
     "leaves rustling underfoot", 0),
    ("digging",
     r"\b(shovel|spade|dug|digging)\b(?=[^.!?]{0,40}\b(dirt|ground|hole|grave|soil|sand)\b)|\b(dug|digging)\b(?=[^.!?]{0,30}\b(hole|grave|dirt)\b)",
     "shovel digging into dirt", 0),
    ("axe",
     r"\b(axe|hatchet)\s+(swung|hit|bit into|chopped|thudded)\b|\b(chopped|split)\s+(?:the|a|an)?\s*(wood|log|firewood)\b",
     "an axe chopping wood", 0),
    ("water",
     r"\b(water|puddle|creek|river|tap)\s+(splashed|splashing|sloshed|gurgled|dripped)\b|\b(splashed|waded|sloshed)\s+(?:through|into)?\s*(?:the|a)?\s*(water|puddle|creek|river)\b",
     "fish splashing in water", 0),
    ("thunder",
     r"\b(thunder\w*|lightning)\b|\bstorm(?:s|y)?\b",
     "thunder", 0),
    ("rain_hit",
     r"\b(rain|sleet)\s+(hammered|pounded|lashed|drummed)\b",
     "heavy rain on a metal roof", 0),
    # --- interiors / misc --------------------------------------------------
    ("gate",
     r"\b(gate|fence gate)\s+(creaked|creaks|creaking|clanged|swung open|swung shut|latched)\b",
     "a gate creaking open", 0),
    ("rope",
     r"\b(rope|cable|chain)s?\s+(strained|creaked|creaking|groaned|tightened|ran out)\b",
     "rope straining under weight", 0),
    ("camera",
     r"\b(camera|shutter)\s+(clicked|clicks|snapped|whirred)\b|\b(took|taking)\s+(?:a|the)\s*(photo|picture|shot)\b",
     "a camera shutter clicking", 0),
    ("electricity",
     r"\b(electricity|wires?|lights?|fluorescent)\s+(buzzed|hummed|flickered|surged)\b",
     "an electric light buzzing", 0),
    ("bag_drop",
     r"\b(dropped|dropped down|set down|slammed down|dumped)\s+(?:the|a|an|my|his|her)?\s*(bag|backpack|suitcase|box|crate|duffel)\b",
     "a heavy bag dropping on the floor", 0),
    ("crow",
     r"\b(crow|crows|raven|ravens|bird|birds)\s+(cawed|caws|cawing|cried|screeched|flapped)\b",
     "a crow cawing once in the distance", 0),
    ("siren",
     r"\b(sirens?)\s+(wailed|wailing|blared|approached|screamed)\b",
     "a siren wailing in the distance", 0),
    ("screams",
     r"\b(scream(?:ed|s|ing)?|shriek(?:ed|s|ing)?|yell(?:ed|s|ing)?)\b",
     "loud scream and sudden footsteps", 0),
]

_NEGATION_RE = re.compile(
    r"(?:\b(?:not|never|no|n't|without|hardly|barely|almost|nearly|didn't|don't|doesn't|"
    r"wouldn't|wouldn't|couldn't|shouldn't|won't|wasn't|weren't|isn't|aren't|hadn't|hasn't|haven't)\b[^.!?,;]{0,14})$",
    re.I)

MAX_ACTION_SFX_PER_STORY = 16
# A paragraph can narrate several separate actions ("I walked in, shut the door
# and sat down"). Capping at one per paragraph silently dropped most of them, so
# the mix was missing hits the narration clearly called for. Three per paragraph
# with a minimum spoken gap keeps every real beat without machine-gunning.
MAX_ACTION_SFX_PER_PARAGRAPH = 4
MIN_ACTION_GAP_CHARS = 40  # ~2s of speech; two cues must not land on one word


# --------------------------------------------------------------------------
# CANONICAL SFX SET (Joe, 2026-10-09)
#
# Simple prompts only. One clean sound per CONCEPT, reused everywhere that
# concept appears - "creak" covers door creak, floor creak, hinge, gate and
# stairs; "water drop" covers water, blood and leaks. Long descriptive prompts
# produced muddy, over-specific audio and left the mix missing hits whenever the
# exact phrasing was not cached, so every rule now resolves to this short set.
#
# (prompt, seconds, repeat_s): repeat_s > 0 means the sound is periodic and is
# rendered as one hit every repeat_s seconds across the cue's window - a
# dripping tap is "water drop" every 2.5 s unless the story says otherwise.
# --------------------------------------------------------------------------
CANONICAL_SFX: dict[str, tuple[str, float, float]] = {
    # movement / doors / room
    "footsteps":    ("footsteps", 2.0, 0.0),
    "ran":          ("running footsteps", 1.5, 0.0),
    "door_open":    ("door open", 1.5, 0.0),
    "door_close":   ("door close", 1.5, 0.0),
    "door_slam":    ("door slam", 1.0, 0.0),
    "door_creak":   ("creak", 1.5, 0.0),
    "hinge_squeak": ("creak", 1.5, 0.0),
    "gate":         ("creak", 1.5, 0.0),
    "floorboard":   ("creak", 1.5, 0.0),
    "stairs":       ("creak", 1.5, 0.0),
    "bed":          ("bed creak", 1.5, 0.0),
    "knock":        ("knock", 1.5, 0.0),
    "door_lock":    ("lock click", 0.5, 0.0),
    "doorbell":     ("doorbell", 2.0, 0.0),
    "chair":        ("chair scrape", 1.0, 0.0),
    "chair_scrape": ("chair scrape", 1.0, 0.0),
    "light_switch": ("light switch", 0.5, 0.0),
    "window":       ("window open", 1.5, 0.0),
    # water (also blood / leaks) - periodic by default
    "tap":          ("water drop", 1.0, 2.5),
    "drip":         ("water drop", 1.0, 2.5),
    "water":        ("splash", 1.5, 0.0),
    # devices
    "alarm":        ("alarm beep", 2.0, 0.0),
    "phone_ring":   ("phone ring", 3.0, 0.0),
    "fridge":       ("fridge hum", 2.0, 0.0),
    "electricity":  ("electricity buzz", 1.0, 0.0),
    "camera":       ("camera shutter", 0.5, 0.0),
    # objects
    "book":         ("page turn", 1.0, 0.0),
    "paper":        ("paper rustle", 1.0, 0.0),
    "keys":         ("keys", 1.0, 0.0),
    "glass_break":  ("glass break", 1.5, 0.0),
    "bottle":       ("glass clink", 1.0, 0.0),
    "zipper":       ("zipper", 1.0, 0.0),
    "drawer":       ("drawer", 1.0, 0.0),
    "match":        ("match strike", 1.0, 0.0),
    "candle":       ("candle blow", 1.0, 0.0),
    "writing":      ("writing", 1.5, 0.0),
    "typing":       ("typing", 1.5, 0.0),
    "bag_drop":     ("bag drop", 1.0, 0.0),
    # weapons / injury
    "gun_cock":     ("gun cock", 1.0, 0.0),
    "gun_draw":     ("gun cock", 1.0, 0.0),
    "gunshot":      ("gunshot", 2.0, 0.0),
    "handcuffs":    ("handcuffs", 0.5, 0.0),
    "body_fall":    ("body fall", 1.5, 0.0),
    "drag":         ("drag", 2.0, 0.0),
    # vehicles
    "car_door":     ("car door", 1.5, 0.0),
    "engine":       ("engine start", 2.0, 0.0),
    "tyres":        ("tyres screech", 2.0, 0.0),
    "seatbelt":     ("seatbelt", 0.5, 0.0),
    "siren":        ("siren", 3.0, 0.0),
    # body
    "heart":        ("heartbeat", 1.0, 0.0),
    "breath":       ("breathing", 3.0, 0.0),
    "vomit":        ("vomit", 2.5, 0.0),
    "cough":        ("cough", 1.5, 0.0),
    "intimacy":     ("intimacy", 3.0, 0.0),
    "screams":      ("scream", 2.0, 0.0),
    # outdoors
    "branch_snap":  ("branch snap", 1.0, 0.0),
    "leaves":       ("leaves rustle", 1.5, 0.0),
    "digging":      ("digging", 2.0, 0.0),
    "axe":          ("axe chop", 1.5, 0.0),
    "rain_hit":     ("rain hit", 1.5, 0.0),
    "thunder":      ("thunder", 3.0, 0.0),
    "crow":         ("crow", 2.0, 0.0),
    "rope":         ("rope strain", 1.5, 0.0),
}

DEFAULT_SFX_SECONDS = 2.0


def canonical_for(rule: str, fallback_prompt: str) -> tuple[str, float, float]:
    """Resolve a rule to its canonical (prompt, seconds, repeat_s)."""
    if rule in CANONICAL_SFX:
        return CANONICAL_SFX[rule]
    return (fallback_prompt, DEFAULT_SFX_SECONDS, 0.0)


# Model- or author-written sound prompts are folded onto the canonical set so
# the library stays one clean sound per concept instead of accumulating
# near-duplicate wordings. Specific concepts come first; anything unmatched is
# left alone (it may be a genuinely different sound).
_CANON_MATCH: list[tuple[str, str]] = [
    (r"car door|truck door|vehicle door|driver'?s door", "car door"),
    (r"door ?slam|slam(?:med|ming)? (?:the |a )?door|doors? slam", "door slam"),
    (r"(?:open|opening)\s+(?:the\s+)?door|door\s+open(?:s|ing)?|creak\w*\s+open|(?:pushed|pulled|swung|forced)\s+(?:the\s+)?(?:door\s+)?open", "door open"),
    (r"doors? (?:clos|shut)|clos\w* (?:the |a )?door|shut\w* (?:the |a )?door", "door close"),
    (r"creak|hinge|floorboard|stair\w* creak|groan\w* wood|bed spring", "creak"),
    (r"knock|rapping|rap on|tap\w* on (?:the |a )?(?:door|window|glass|wood)", "knock"),
    (r"doorbell|door bell", "doorbell"),
    (r"lock (?:click|turn|unlock)|keys? in (?:the )?lock|latch", "lock click"),
    (r"footstep|footsteps|foot fall|walking", "footsteps"),
    (r"running|sprint|bolt\w* (?:away|off)|rush\w* (?:down|up)", "running footsteps"),
    (r"chair|stool|bench|seat scrap", "chair scrape"),
    (r"light switch|switch (?:click|flip)|lamp switch", "light switch"),
    (r"window (?:open|slid|slide|rais)", "window open"),
    (r"water drop|drip|dripping|leak|trickl|blood drip|faucet|tap run|plumbing", "water drop"),
    (r"glass (?:break|shatter|smash)|shatter\w* glass|breaking glass", "glass break"),
    (r"glass (?:clink|bottle|jar|clank)|bottle (?:clink|slam)|clinking glass", "glass clink"),
    (r"gun ?shot|gunfire|shot fired|pistol shot|rifle shot", "gunshot"),
    (r"gun ?cock|chamber\w* a round|rack\w* (?:the )?(?:slide|shotgun)|hammer (?:of a gun )?cock", "gun cock"),
    (r"alarm|beep\w*", "alarm beep"),
    (r"phone (?:ring|call)|telephone ring|ringing (?:phone|telephone)", "phone ring"),
    (r"heart ?beat|heart (?:pound|thump|racing)", "heartbeat"),
    (r"breath|breathing|exhale|inhal", "breathing"),
    (r"scream|shriek|yell", "scream"),
    (r"cough|splutter|choking", "cough"),
    (r"vomit|throw\w* up|retch", "vomit"),
    (r"paper (?:rustl|crinkl|tear|slid)|page (?:turn|rustl)|book (?:open|clos)|envelope", "paper rustle"),
    (r"typ(?:e|ing)|keyboard", "typing"),
    (r"pen (?:scratch|writ)|writing|pencil", "writing"),
    (r"keys? jingl|keyring|keys? rattl|jangle", "keys"),
    (r"zipper|zip (?:open|clos)|unzip", "zipper"),
    (r"drawer|cabinet|cupboard", "drawer"),
    (r"match (?:strike|light)|striking a match|striking match", "match strike"),
    (r"candle", "candle blow"),
    (r"splash|water (?:hit|fall)|scuba|dunk", "splash"),
    (r"siren|police whistle", "siren"),
    (r"rain (?:hit|hammer|lash|on|against|beat|pound|drum)|downpour (?:hit|on)|heavy rain", "rain hit"),
    (r"thunder|lightning|thunderclap", "thunder"),
    (r"branch|twig|snap", "branch snap"),
    (r"leaves|foliage rustl", "leaves rustle"),
    (r"shovel|dig\w*|spade", "digging"),
    (r"axe|hatchet|chopping wood", "axe chop"),
    (r"crow|caw\w*|raven", "crow"),
    (r"rope|harness|strap strain|pulley", "rope strain"),
    (r"camera (?:shutter|click)|shutter", "camera shutter"),
    (r"electric\w* (?:buzz|hum)|light buzz|flicker\w* (?:light|bulb)", "electricity buzz"),
    (r"engine|ignition|motor start|car start", "engine start"),
    (r"tyre|tire screech|skid", "tyres screech"),
    (r"seatbelt|seat belt", "seatbelt"),
    (r"fridge|refrigerator|freezer hum", "fridge hum"),
    (r"bag (?:drop|fall)|backpack (?:drop|fall)|suitcase", "bag drop"),
    (r"body (?:fall|hit|drop)|collapse|thud of a body", "body fall"),
    (r"drag|scrap\w* (?:across|along)|haul", "drag"),
    (r"handcuff|shackle", "handcuffs"),
    (r"intima|moan|bedroom sounds", "intimacy"),
]

# canonical prompt -> the rule that owns it (for dedupe against the action rules)
_CANON_PROMPT_RULE: dict[str, str] = {
    "footsteps": "footsteps", "running footsteps": "ran",
    "door open": "door_open", "door close": "door_close",
    "door slam": "door_slam", "creak": "door_creak",
    "knock": "knock", "doorbell": "doorbell", "lock click": "door_lock",
    "chair scrape": "chair", "bed creak": "bed", "light switch": "light_switch",
    "window open": "window", "water drop": "tap", "splash": "water",
    "alarm beep": "alarm", "phone ring": "phone_ring", "fridge hum": "fridge",
    "electricity buzz": "electricity", "camera shutter": "camera",
    "page turn": "book", "paper rustle": "paper", "keys": "keys",
    "glass break": "glass_break", "glass clink": "bottle", "zipper": "zipper",
    "drawer": "drawer", "match strike": "match", "candle blow": "candle",
    "writing": "writing", "typing": "typing", "bag drop": "bag_drop",
    "gun cock": "gun_cock", "gunshot": "gunshot", "handcuffs": "handcuffs",
    "body fall": "body_fall", "drag": "drag", "car door": "car_door",
    "engine start": "engine", "tyres screech": "tyres", "seatbelt": "seatbelt",
    "siren": "siren", "heartbeat": "heart", "breathing": "breath",
    "vomit": "vomit", "cough": "cough", "intimacy": "intimacy",
    "scream": "screams", "branch snap": "branch_snap",
    "leaves rustle": "leaves", "digging": "digging", "axe chop": "axe",
    "rain hit": "rain_hit",
    "thunder": "thunder", "crow": "crow", "rope strain": "rope",
}


def canonicalise(prompt: str) -> tuple[str, float, float, str] | None:
    """Fold a free-text sound prompt onto the canonical set, if it matches.

    Returns (prompt, seconds, repeat_s, rule) so callers can also dedupe against
    the deterministic action rules instead of firing the same sound twice.
    """
    text = str(prompt or "").casefold()
    if not text:
        return None
    for rx, name in _CANON_MATCH:
        if re.search(rx, text):
            rule = _CANON_PROMPT_RULE.get(name, "")
            entry = CANONICAL_SFX.get(rule)
            if entry:
                return (entry[0], entry[1], entry[2], rule)
    return None


def _spans_to_skip(paragraph: str) -> list[tuple[int, int]]:
    """Ranges where an action cue must NOT be taken from."""
    spans: list[tuple[int, int]] = []
    try:
        import sound_meta
        spans += [(span.start, span.end) for span in sound_meta.extract_candidates(paragraph)]
    except Exception:  # noqa: BLE001 - detection must never hard-fail on this
        pass
    for match in re.finditer(r"\u201c[^\u201d]+\u201d|\"[^\"]+\"|\u2018[^\u2019]+\u2019", paragraph):
        spans.append((match.start(), match.end()))
    return spans


def _inside(span: tuple[int, int], ranges: list[tuple[int, int]]) -> bool:
    return any(span[0] < end and start < span[1] for start, end in ranges)


def detect_actions(paragraphs: list[str], context: dict | None = None) -> list[dict]:
    """Deterministic action cues: up to 3 per paragraph, capped per story.

    Every rule gets one look per paragraph, then the candidates are chosen in
    NARRATION ORDER (not rule-table order) so the cues kept are the earliest
    actions the paragraph actually narrates. Returns
    [{"para", "anchor", "prompt", "rule", "source": "action"}].
    """
    ctx = context or story_context(paragraphs)
    out: list[dict] = []
    for para_num, paragraph in enumerate(paragraphs, 1):
        if len(out) >= MAX_ACTION_SFX_PER_STORY:
            break
        skip = _spans_to_skip(paragraph)
        candidates: list[tuple[int, str, str, str, tuple[int, int]]] = []
        for name, rx, prompt, anchor_group in _ACTION_RULES:
            for match in re.finditer(rx, paragraph, re.I):
                span = (match.start(), match.end())
                if _inside(span, skip):
                    continue
                if _NEGATION_RE.search(paragraph[:match.start()]):
                    continue
                anchor = (match.group(anchor_group) if anchor_group
                          else match.group(0)).strip(" .,!?;:-")
                anchor = re.sub(r"\s+", " ", anchor)
                if not anchor or len(re.findall(r"[A-Za-z0-9']+", anchor)) > 6:
                    continue
                resolved = prompt(ctx) if callable(prompt) else prompt
                canon_prompt, canon_seconds, canon_repeat = canonical_for(name, resolved)
                try:
                    import sfx_library
                    if not sfx_library.find(canon_prompt, "sfx", canon_seconds,
                                            seed_text=f"action:{name}:{para_num}"):
                        continue
                except Exception:  # noqa: BLE001 - no unapproved source means no cue
                    continue
                candidates.append((match.start(), name, anchor, canon_prompt,
                                   canon_seconds, canon_repeat, span))
                break   # one candidate per rule per paragraph
        candidates.sort(key=lambda c: c[0])
        taken: list[tuple[int, int]] = []
        for start, name, anchor, canon_prompt, canon_seconds, canon_repeat, span in candidates:
            if (len(taken) >= MAX_ACTION_SFX_PER_PARAGRAPH
                    or len(out) >= MAX_ACTION_SFX_PER_STORY):
                break
            if _inside(span, taken):
                continue
            if any(abs(start - prev[0]) < MIN_ACTION_GAP_CHARS for prev in taken):
                continue
            taken.append(span)
            out.append({"para": para_num, "anchor": anchor, "prompt": canon_prompt,
                        "seconds": canon_seconds, "repeat_s": canon_repeat,
                        "rule": name, "source": "action", "char_offset": start})
    return out
