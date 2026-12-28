"""Keep the repository navigation usable after moving a package or guide."""

import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[2]


def test_internal_markdown_links_exist():
    documents = [ROOT / "README.md"]
    for directory in ("voltlab", "tools", "tests", "docs", "requirements"):
        documents.extend((ROOT / directory).rglob("*.md"))
    for page in documents:
        for href in re.findall(r"\]\(([^)\n]+)\)", page.read_text(encoding="utf-8")):
            url = urlsplit(href)
            if url.scheme in ("https", "http") or not url.path:
                continue
            path = (page.parent / unquote(url.path)).resolve()
            assert path.is_relative_to(ROOT) and path.exists(), (page, href)
            # Windows accepts case-insensitive paths but links on GitHub must match exactly.
            here = ROOT
            for part in path.relative_to(ROOT).parts:
                assert part in {p.name for p in here.iterdir()}, (page, href)
                here /= part


def test_command_inventory_matches_chi660e_2102_message_map():
    """Fingerprint only the command/handler/table addresses from inspect_chi's CSV."""
    import hashlib

    page = (ROOT / "docs/verification/命令覆盖.md").read_text(encoding="utf-8")
    rows = re.findall(r"[|] (0x[0-9a-f]+) [|] (0x[0-9a-f]+) [|] (0x[0-9a-f]+) [|]$", page, re.M)
    assert len(rows) == len({row[2] for row in rows}) == 164
    assert len({row[0] for row in rows}) == 158
    canonical = "\n".join(sorted(" ".join(row) for row in rows))
    assert hashlib.sha256(canonical.encode("ascii")).hexdigest() == (
        "c5a4c040ff7d65955f9fa231e2ed41d42d8e6aa419c0e6f55b880d52415d5f87"
    )
    for section in page.split("\n## ")[1:]:
        overview, evidence = section.split("<details>")
        labels = set(
            re.findall(r"^\| (.+?) \| (?:可用|部分|实机待验|未实现|内部消息) \|", overview, re.M)
        )
        assert labels and labels == set(re.findall(r"^\| (.+?) \| 0x", evidence, re.M))


def test_method_inventory_covers_editor_and_distinguishes_real_samples():
    from voltlab.experiments.methods import CODES, GROUPS, PAGES

    page = (ROOT / "docs/verification/方法覆盖.md").read_text(encoding="utf-8")
    methods = []
    counts = {}
    for row in page.splitlines():
        fields = [s.strip() for s in row.split("|")]
        if len(fields) == 7 and fields[3].isdigit():
            code, name, manual_page, samples = fields[1:5]
            methods.append((code, name, int(manual_page)))
            assert re.fullmatch(r"(?:[1-9]\d* 份|仅构造)", samples)
            counts[code] = int(samples.split()[0]) if samples != "仅构造" else 0
    assert methods == [
        (CODES.get(k, k.upper()), name, PAGES[k]) for group in GROUPS.values() for k, name, *_ in group
    ]
    assert len(counts) == 31 and sum(counts.values()) == 33
    assert {code for code, n in counts.items() if n == 0} == {
        "HMV",
        "PSA",
        "TPA",
        "CPCR",
        "STEP",
        "ISTEP",
        "IPAD",
        "ECN",
        "FTACV",
    }


def test_source_navigation_reaches_each_layer():
    source = ROOT / "voltlab"
    guide = (source / "README.md").read_text(encoding="utf-8")
    links = set(re.findall(r"\]\(([^)\n]+)/\)", guide))
    for layer in source.iterdir():
        if not ((layer / "__init__.py").is_file() or (layer / "index.html").is_file()):
            continue
        assert (layer / "README.md").is_file(), layer.name
        assert layer.name in links, layer.name
