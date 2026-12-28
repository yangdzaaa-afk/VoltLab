"""Keep the repository navigation usable after moving a package or guide."""
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[2]


def test_internal_markdown_links_exist():
    documents = [ROOT / "README.md", ROOT / "tools" / "README.md", *(ROOT / "docs").rglob("*.md")]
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
