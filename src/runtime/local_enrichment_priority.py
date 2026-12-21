"""Recall-first *fetch order* for EURAXESS listing-only observations.

This is not an evaluator, eligibility filter, or closure signal. Every listing
is still uploaded independently; even zero-signal records remain eligible.
"""
import re
import unicodedata


def _norm(value):
    text = unicodedata.normalize("NFKD", str(value or "").casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def _phrases(values):
    return re.compile(r"\b(?:" + "|".join(re.escape(_norm(v)) for v in values) + r")\b")


_CORE = _phrases((
    "exercise physiology", "exercise science", "exercise sciences", "exercise neuroscience",
    "physical activity", "physical exercise", "exercise training", "exercise intervention",
    "exercise interventions", "exercise prescription", "exercise oncology", "sports science",
    "sport science", "sport sciences", "sports sciences", "kinesiology", "human movement",
    "motor control", "neuromotor science", "cardiorespiratory fitness", "health promotion", "brain health",
    "cognitive neuroscience", "brain connectivity", "human brain", "brain development", "clinical neuropsychology", "neuropsychology", "human physiology", "cardiovascular physiology", "musculoskeletal rehabilitation", "psychophysiology", "psychosocial stress", "psychological stress",
    "stress recovery", "physiotherapy", "physical rehabilitation", "cardiac rehabilitation",
    "pulmonary rehabilitation", "healthy ageing", "healthy aging", "active ageing", "active aging",
    "activité physique", "sciences du sport", "physiologie de l exercice",
    "actividad física", "fisiología del ejercicio", "ciencias del deporte",
    "sportwissenschaft", "sportwissenschaften", "bewegungswissenschaft", "bewegungswissenschaften",
    "körperliche aktivität", "attività fisica", "scienze motorie",
    "atividade física", "ciências do desporto", "bewegingswetenschappen", "lichamelijke activiteit",
))
_ADJACENT = _phrases((
    "exercise", "sport", "sports", "fitness", "neuroscience", "neurosciences", "neurobiology",
    "cognition", "cognitive", "neuroimaging", "fmri", "brain", "mental health", "depression", "anxiety", "rehabilitation", "neurophysiology", "neuromodulation", "sleep medicine", "muscle regeneration", "skeletal muscle", "muscle physiology", "physiology of the muscle",
    "public health", "ageing", "aging", "older adults", "older people", "gerontology",
    "chronic disease", "digital health", "wearables", "wearable", "behaviour change",
    "behavior change", "health psychology", "cortisol", "autonomic nervous system",
    "clinical research", "clinical trial", "randomised controlled trial", "randomized controlled trial",
    "programme evaluation", "program evaluation", "implementation science",
    "physical therapy", "kinésithérapie", "fisioterapia", "neurociencia", "neurowissenschaften",
    "santé publique", "salud pública", "santé mentale", "salud mental",
))
_TARGET_ROLE = re.compile(
    r"\b(?:post\s?doc(?:toral|torant|torale)?|postdoctoral|research fellow|research associate|"
    r"research scientist|researcher|research assistant|lecturer|assistant professor|associate professor|"
    r"academic staff member|professor|professorship|professeur|chercheur|chercheuse|investigador|investigadora|wissenschaftlicher mitarbeiter|"
    r"wissenschaftliche mitarbeiterin|ricercatore|ricercatrice|onderzoeker)\b"
)
_DOCTORAL_ROLE = re.compile(
    r"\b(?:phd|ph d|doctoral|doctorants?|doctorantes?|doctorando|doctoranda|doktorand|"
    r"doktorandin|predoctoral|dottorando|dottoranda|promovendus|promovenda|without a doctorate|without doctorate|ohne doktorat)\b"
)


def priority(record):
    """Return (topic tier, title role tier), not a suitability decision.

    Core title > core listing > adjacent title > adjacent listing > unknown.
    Explicit doctoral titles are deprioritized, never excluded; mixed
    postdoc/doctoral titles remain eligible for the target role priority.
    """
    title = _norm((record.get("position") or {}).get("title_raw"))
    context = _norm((record.get("raw_extra") or {}).get("listing_context"))
    if _CORE.search(title):
        topic = 4
    elif _CORE.search(context):
        topic = 3
    elif _ADJACENT.search(title):
        topic = 2
    elif _ADJACENT.search(context):
        topic = 1
    else:
        topic = 0
    target = bool(_TARGET_ROLE.search(title))
    # An explicit postdoc option wins over a combined PhD/postdoc label.
    postdoc = bool(re.search(r"\bpost\s?doc(?:toral|torant|torale)?\b", title))
    doctoral = bool(_DOCTORAL_ROLE.search(title)) and not postdoc
    return (max(0, topic - 3) if doctoral else topic, 0 if doctoral else 2 if target else 1)


def _deadline(record):
    return (record.get("dates") or {}).get("deadline_at") or "9999"


def _identity(record):
    source = record.get("source") or {}
    return (source.get("retrieved_at") or "", str(source.get("source_job_id") or ""))


def select_pending(records, limit, *, today):
    """Rank valid dates; reserve one in five slots for older remaining evidence.

    The exploratory slot is deliberately outside strict priority order. A
    low-signal listing can still be relevant after obtaining the full JD.
    """
    if limit <= 0:
        return []
    eligible = [r for r in records if _deadline(r)[:10] >= today]
    def order(r):
        topic, role = priority(r)
        return (-topic, -role, _deadline(r), *_identity(r))
    ranked = sorted(eligible, key=order)
    if len(ranked) <= limit or limit < 5:
        return ranked[:limit]
    reserve = limit // 5
    main = ranked[:limit - reserve]
    rest = ranked[limit - reserve:]
    # Prefer older non-doctoral or unknown listings for exploration; ties reproducible.
    explore = sorted(rest, key=lambda r: (priority(r)[1] == 0, *_identity(r), _deadline(r)))[:reserve]
    return main + explore
