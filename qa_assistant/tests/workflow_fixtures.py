"""A small synthetic checkout and catalogue for workflow tests."""

from pathlib import Path

from backend.api.assistant_api.core.config import Settings

SPEC = """# Spec

## 1. Basket

### 1.1 Limits

A basket holds 1 to 5 items.

```text
## 9. not a heading
```

## 2. Other

Nothing.
"""

TICKETS = (
    "ticket_id,title,story,acceptance_criteria,module,priority,status,spec_sections\n"
    'TX-1,Limits,Story,"AC-1-1: A basket of 5 items is accepted. | '
    'AC-1-2: A basket of 6 items is refused.",shop,high,ready_for_test,§1.1\n'
    'TX-2,Speed,Story,"AC-2-1: The shop is fast enough.",shop,low,ready_for_test,\n'
)

STORIES = """# User stories

## TX-1: Limits [§1.1]

## TX-2: Speed
"""


def make_settings(root: Path, maintainers: frozenset[str] = frozenset({"alice"})) -> Settings:
    files = {
        "sut/docs/FUNCTIONAL_SPEC.md": SPEC,
        "sut/tests/test_shop.py": "def test_five_items():\n    assert True\n",
        "catalogue/tabular_data/tickets.csv": TICKETS,
        "catalogue/source_documents/user_stories.md": STORIES,
    }
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return Settings(
        sut_path=root / "sut",
        catalogue_path=root / "catalogue",
        database_path=root / "data" / "workflow.sqlite3",
        sut_revision="abc123",
        maintainers=maintainers,
    )
