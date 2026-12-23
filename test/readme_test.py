"""The SQL examples in the README are in the layout it describes."""

import re
from pathlib import Path

import pytest
from sqlfluff.core import FluffConfig, Linter

README = (Path(__file__).parent.parent / "README.md").read_text(encoding="utf8")
EXAMPLES = re.findall(r"```sql\n(.*?)```", README, re.DOTALL)


@pytest.mark.parametrize("sql", EXAMPLES)
def test_example_is_accepted(sql):
    """Lint finds nothing in an example, so fix leaves it as it is."""
    config = FluffConfig(overrides={"dialect": "postgres", "rules": "river.keywords"})
    if "INNER JOIN" in sql:
        config.set_value(["rules", "river.keywords", "join_position"], "text")
    linted = Linter(config=config).lint_string(sql, fix=True)
    assert linted.tree and not linted.get_violations()
    assert linted.fix_string()[0] == sql


def test_examples_were_found():
    """The pattern above still matches the README."""
    assert len(EXAMPLES) == 3
