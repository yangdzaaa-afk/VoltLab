"""Searchable built-in guide. Equations and plan summaries have a single source of truth."""

from voltlab.analysis.equations import RULES
from voltlab.desktop.guide.english import translate
from voltlab.desktop.guide.methods import methods
from voltlab.desktop.guide.operations import ARTICLES
from voltlab.experiments.station import program

LINKS = {
    "start": ["reference", "projects", "record", "capture"],
    "projects": ["record", "batch", "plots"],
    "reference": ["tables", "peaks"],
    "peaks": ["processing", "quant", "reference"],
    "tables": ["reference", "batch"],
    "record": ["projects", "capture", "batch"],
    "capture": ["record", "tables"],
    "plots": ["tables", "record"],
    "processing": ["peaks", "tables"],
    "impedance": ["method-eis", "calc-corner", "calc-rct"],
    "simulation": ["method-cv", "calc-randles", "calc-surface"],
    "quant": ["peaks", "tables"],
    "batch": ["tables", "record"],
    "about": ["start"],
}


def _search_text(page):
    rule = page.get("calculator", {})
    return " ".join(
        text
        for text in (
            page["title"],
            page.get("group", ""),
            page.get("displayGroup", ""),
            page.get("note", ""),
            page.get("relation", ""),
            *(text for section in page.get("articles", []) for text in section),
            rule.get("condition", ""),
            rule.get("expression", ""),
            *(field["label"] for field in rule.get("fields", [])),
        )
        if text
    )


def catalog(language=None):
    topics = [
        dict(id=key, title=title, category="使用帮助", articles=content, related=LINKS[key])
        for key, (title, content) in ARTICLES.items()
    ]
    instructions = methods()
    for item in instructions:
        item["related"] = ["calc-" + k for k in item["rules"]]
    topics.extend(instructions)
    for key, rule in RULES.items():
        relevant = [item["id"] for item in instructions if key in item["rules"]]
        topics.append(
            dict(
                id="calc-" + key,
                title=rule.name,
                category="公式试算",
                calculator=rule.description(key),
                related=relevant,
            )
        )
    if language is None:
        # Keep the original no-argument API's Chinese response unchanged.
        return topics
    if language not in ("zh-CN", "en-navigation-preview"):
        raise ValueError("Unsupported help language")
    for index, topic in enumerate(topics):
        english = translate(topic)
        if language == "en-navigation-preview":
            english["searchAliases"] = _search_text(topic)
            topics[index] = english
        else:
            topic["searchAliases"] = _search_text(english)
    return topics


def setting(row):
    """Only include a summary for the design currently open. Avoid copying filenames or curves."""
    d = program(row, summary=True)
    return {key: d[key] for key in ("note", "duration", "samples", "warnings", "notes", "recording")}
