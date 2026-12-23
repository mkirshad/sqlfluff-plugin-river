"""The river layout rule."""

from pathlib import Path
from typing import Any

from sqlfluff.core.rules import BaseRule, LintResult, RuleContext
from sqlfluff.core.rules.crawlers import RootOnlyCrawler
from sqlfluff.core.templaters import TemplatedFile

from sqlfluff_plugin_river.layout import river_layout


class Rule_River_RV01(BaseRule):
    """Keywords should end at the river.

    **Anti-pattern**

    .. code-block:: sql

        SELECT
            a,
            b
        FROM foo
        WHERE a = 1
            AND b = 2

    **Best practice**

    .. code-block:: sql

        SELECT a,
               b
          FROM foo
         WHERE a = 1
           AND b = 2

    With ``join_position = text``, joins start to the right of the river, as in
    `sqlstyle.guide <https://www.sqlstyle.guide/>`_. A plain ``JOIN`` still ends
    at the river.

    .. code-block:: sql

        SELECT a
          FROM foo
               INNER JOIN bar
               ON foo.id = bar.id
                  AND bar.c = 1

    Turn off ``LT02`` and ``LT09`` when using this rule.
    """

    name = "river.keywords"
    groups = ("all", "river")
    config_keywords = ["join_position"]  # noqa: RUF012
    join_position: str
    crawl_behaviour = RootOnlyCrawler()
    is_fix_compatible = True
    targets_templated = True
    template_safe_fixes = True

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        # The renders of the current file, and the lines each one decided.
        self._renders: list[tuple[TemplatedFile, dict[int, int]]] = []
        self._path: Path | None = None
        self._config: Any = None

    def _is_new(self, file: TemplatedFile, path: Path | None, config: Any) -> bool:
        """Whether this is another file, and not another render of the last one.

        Two files can have the same text. Then the first render comes back, as a
        new object. Another render of the same file can have the same text too, if
        two branches hold the same code, but it is sliced differently.
        """
        renders = [render for render, _ in self._renders]
        if not renders or any(render is file for render in renders):
            return False
        first = renders[0]
        return (
            path != self._path
            or config is not self._config  # All renders of a file share one.
            or first.source_str != file.source_str
            or (
                first.templated_str == file.templated_str
                and first.sliced_file == file.sliced_file
            )
        )

    def _eval(self, context: RuleContext) -> list[LintResult]:
        """Compare each line with its river column.

        SQLFluff renders a file with Jinja blocks several times, to show every
        branch. A line after a block can mean something else in each render, and
        then the fixes would undo each other on every run. So the first render,
        which is the file as it really is, decides first. The others only
        decide the lines it doesn't show.
        """
        assert context.config
        file = context.templated_file
        if file is None or self._is_new(file, context.path, context.config):
            self._renders = []
        self._path = context.path
        self._config = context.config
        settled: dict[int, int] = {}
        position = len(self._renders)
        for idx, (render, lines) in enumerate(self._renders):
            if render is file:
                position = idx
                break
            for key, column in lines.items():
                settled.setdefault(key, column)
        layout = river_layout(
            context.segment,
            max_line_length=context.config.get("max_line_length"),
            indent=context.config.get("tab_space_size", section="indentation"),
            settled=settled,
            join_position=self.join_position,
        )
        if file:
            lines = {k: col for k, col in layout.lines.items() if col is not None}
            self._renders[position:] = [(file, lines)]
        return layout.results
