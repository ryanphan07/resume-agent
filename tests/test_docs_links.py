"""Links and repo paths in the docs point at something that exists."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DOCS = ["README.md", "COMMANDS.md", "HOW_TO_USE.md", "docs/architecture.md"]
# Only these folders are in the repo; data\, jobs\ and resumes\ paths exist on the user's PC alone.
REPO_DIRS = ("resume_tools", "tests", "tools", "guide", "google", "docs", ".claude", ".github")
GENERATED = {"APPLY_KIT.md"}
LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
CODE = re.compile(r"```.*?\n(.*?)```|`([^`\n]+)`", re.S)


def slugs(text: str) -> set[str]:
    """GitHub's anchor for each heading."""
    heads = re.findall(r"^#{1,6} +(.+?) *$", re.sub(r"```.*?```", "", text, flags=re.S), re.M)
    return {re.sub(r"[^\w\- ]", "", h.lower()).replace(" ", "-") for h in heads}


def broken(doc: Path, root: Path = ROOT) -> list[str]:
    text = doc.read_text(encoding="utf-8")
    bad = []
    for target in LINK.findall(re.sub(r"```.*?```", "", text, flags=re.S)):
        if re.match(r"[a-z]+:", target):
            continue
        name, _, anchor = target.partition("#")
        path = doc.parent / name if name else doc
        if not path.exists():
            bad.append(target)
        elif anchor and anchor not in slugs(path.read_text(encoding="utf-8")):
            bad.append(target)
    for block, span in CODE.findall(text):
        for token in (block or span).split():
            token = token.strip("\"'(),;:").replace("\\", "/").removeprefix("./").rstrip("./")
            if any(c in token for c in "<>*%$") or not token or token in GENERATED:
                continue
            if "/" in token and token.split("/")[0] in REPO_DIRS:
                found = (root / token).exists()
            elif "/" not in token and re.fullmatch(r"[\w.-]+\.(ps1|py|gs)|[A-Z_]+\.md|requirements[\w-]*\.txt", token):
                found = any((root / d / token).exists() for d in ("", "resume_tools", "google", "tools"))
                found = found or token in ("problem_N.py", "solution_N.py")
            else:
                continue
            if not found:
                bad.append(token)
    return bad


@pytest.mark.parametrize("name", DOCS)
def test_links_and_paths_exist(name):
    assert broken(ROOT / name) == []


def test_a_broken_link_or_path_is_reported(tmp_path):
    (tmp_path / "there.md").write_text("## 8. The Google Sheet\n", encoding="utf-8")
    doc = tmp_path / "doc.md"
    doc.write_text("[ok](there.md#8-the-google-sheet) [gone](gone.md) [head](there.md#nope) [web](https://x.example)\n"
                   "`resume_tools\\gone.py` `gone.ps1` `data\\mine.md`\n\n```\npython tools/gone.py\n```\n",
                   encoding="utf-8")
    assert broken(doc, tmp_path) == ["gone.md", "there.md#nope", "resume_tools/gone.py", "gone.ps1", "tools/gone.py"]
