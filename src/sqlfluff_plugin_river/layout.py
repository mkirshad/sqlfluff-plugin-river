"""Work out the river column of every line, in one pass from top to bottom.

The river sits after the sixth character of a query, because SELECT has six
letters. The first word of each clause ends there, and the clause's text starts
one space later. Only the first word counts, so ``LEFT JOIN`` and ``GROUP BY``
do not move the river and there is no need to look for the longest keyword.

A nested query hangs from the column where it starts. By the time we reach it,
everything above and to its left is already placed, so that column is known.
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from itertools import pairwise

from sqlfluff.core.helpers.slice import is_zero_slice
from sqlfluff.core.parser import BaseSegment
from sqlfluff.core.parser.segments import NewlineSegment, WhitespaceSegment
from sqlfluff.core.rules import LintFix, LintResult

RIVER = len("SELECT")
STAY = -1  # In place of a column: the line was decided, and stays as it is.

# Queries whose own text starts after the river.
CLAUSE_QUERIES = {"select_statement", "update_statement", "delete_statement"}
# Queries made of other queries or lists, which start at the query's first column.
OUTER_QUERIES = {"with_compound_statement", "set_expression", "insert_statement"}
QUERIES = CLAUSE_QUERIES | OUTER_QUERIES
# Words which start a clause, though SQLFluff puts them inside the one before.
INNER_CLAUSES = {"OFFSET", "FETCH", "START", "CONNECT"}
# The parts of ON CONFLICT ... DO UPDATE SET ... WHERE, and the words which start
# a clause there.
CONFLICT = {"upsert_clause", "conflict_target", "conflict_action"}
CONFLICT_CLAUSES = {"ON", "DO", "SET", "WHERE"}


@dataclass(frozen=True)
class Frame:
    """Where a line should start, for the part of the query we are in."""

    text: int | None = None  # None: keep the line where it is.
    base: int = 0
    river: int | None = None  # The column where keywords end.
    logic: int | None = None  # The column where a leading AND or OR ends.
    comma: int | None = None
    join: int | None = None  # Where a join starts, if it doesn't end at the river.


KEEP = Frame()


@dataclass
class Block:
    """An open Jinja block."""

    loops: bool  # A for loop which is rendered more than once.
    col: int | None = None  # The column of the first line of this branch.


@dataclass
class Waiting:
    """A line with no code of its own, which goes where the next code goes."""

    seg: BaseSegment
    space: BaseSegment | None
    newline: BaseSegment | None


def is_tag(seg: BaseSegment) -> bool:
    """Whether this is a Jinja statement, like ``{% if x %}``."""
    return seg.is_type("placeholder") and seg.pos_marker.source_str().startswith("{%")


def is_empty_tag(seg: BaseSegment) -> bool:
    """Whether this is a ``{% set %}`` tag, or a macro or variable with no output."""
    return seg.is_type("placeholder") and seg.block_type == "templated"


def same_source(one: slice, two: slice | None) -> bool:
    """Whether two tokens come from the same ``{{ ... }}``.

    The pieces of a macro's output can have slightly different positions.
    """
    return two is not None and (
        one == two or (one.start < two.stop and two.start < one.stop)
    )


def river_layout(
    root: BaseSegment,
    max_line_length: int,
    indent: int,
    settled: dict[int, int] | None = None,
    join_position: str = "river",
) -> "RiverLayout":
    """Lay out a file.

    A line in a Jinja loop is written once but rendered many times. It gets one
    column: the first one a rendered copy can decide. Where the first copy can't
    decide it, a second pass tells it what a later copy decided.
    """
    known: dict[int, int] = {}
    args = (root, max_line_length, indent, join_position)
    layout = RiverLayout(*args, known, settled)
    for _ in range(3):
        if layout.loop_lines == known:
            break
        known = layout.loop_lines
        layout = RiverLayout(*args, known, settled)
    return layout


class RiverLayout:
    """One pass over a parsed file."""

    def __init__(
        self,
        root: BaseSegment,
        max_line_length: int,
        indent: int,
        join_position: str = "river",
        known: dict[int, int] | None = None,
        settled: dict[int, int] | None = None,
    ):
        self.root = root
        self.raws = [
            seg
            for seg in root.raw_segments
            if not seg.is_meta or seg.is_type("placeholder")
        ]
        self.index = {id(seg): idx for idx, seg in enumerate(self.raws)}
        self.max_line_length = max_line_length
        self.indent = indent
        self.join_position = join_position
        self.off = self.find_off(root)
        self.unsafe = self.find_unsafe(root)
        self.col: int | None = None  # None: at the start of a line.
        self.newline: BaseSegment | None = None  # The one before this line.
        self.space: BaseSegment | None = None  # The indent of this line.
        # Jinja tags before the first code of this line.
        self.lead: BaseSegment | None = None
        self.lead_width = 0
        self.pull = 0  # The width of the tags before a query's first word.
        self.lead_skips = False  # They hide code which another render shows.
        self.waiting: list[Waiting] = []
        self.inside: set[int] = set()  # Later lines of block comments.
        self.in_block = False  # Inside a block comment of several lines.
        self.shift = 0  # How far that comment's first line moved.
        self.joined: set[int] = set()
        self.last_source = None
        self.loops = {
            seg.block_uuid for seg in root.raw_segments if seg.is_type("template_loop")
        }
        self.blocks: list[Block] = []
        self.known = known or {}
        self.loop_lines: dict[int, int] = {}
        # Lines which an earlier render of this file has decided.
        self.settled = settled or {}
        self.lines: dict[int, int | None] = {}  # What this render decided.
        self.results: list[LintResult] = []
        self.walk_file(root)

    # --- Placing single tokens ---

    def split_runs(self) -> list[list[int]]:
        """Find each run of spaces which Jinja splits into several tokens.

        For example, the indent and the second space of ``  {# a #} -- b`` are one
        run. SQLFluff gives each piece the position of the whole run.
        """
        runs: list[list[int]] = []
        last: int | None = None
        for idx, seg in enumerate(self.raws):
            if seg.is_type("placeholder"):
                continue
            if seg.is_type("whitespace") and last is not None:
                before = self.raws[last]
                templated = seg.pos_marker.templated_slice
                if (
                    before.is_type("whitespace")
                    and before.pos_marker.templated_slice == templated
                    and not is_zero_slice(templated)
                ):
                    if runs and runs[-1][-1] == last:
                        runs[-1].append(idx)
                    else:
                        runs.append([last, idx])
            last = idx
        return runs

    def find_unsafe(self, root: BaseSegment) -> set[int]:
        """Find the tokens which no fix should touch, because of split spaces.

        If something changes in the same list, e.g. the indent of another column of
        that SELECT, SQLFluff can write the code between them wrongly. If the spaces
        are between clauses or statements, only their own line is unsafe. But with
        three pieces or more, SQLFluff also gets the sizes wrong, and then nothing
        near them is safe.
        """
        unsafe: set[int] = set()
        whole: set[int] = set()  # Parts of which every token is unsafe.
        for run in self.split_runs():
            for idx in run:
                if id(self.raws[idx]) in whole:
                    continue
                parent = root.path_to(self.raws[idx])[-1].segment
                if len(run) > 2 or not parent.is_type("file", "batch", *QUERIES):
                    whole.update(id(raw) for raw in parent.raw_segments)
                    continue
                start = end = idx
                while start > 0 and not self.raws[start].is_type("newline"):
                    start -= 1
                while end < len(self.raws) and not self.raws[end].is_type("newline"):
                    end += 1
                unsafe.update(id(raw) for raw in self.raws[start:end])
        unsafe |= whole
        # The copies of a line in a loop share its place in the file.
        places = {
            self.place_in_source(raw)
            for raw in self.raws
            if id(raw) in unsafe and not is_zero_slice(raw.pos_marker.source_slice)
        }
        unsafe.update(
            id(raw) for raw in self.raws if self.place_in_source(raw) in places
        )
        return unsafe

    @staticmethod
    def place_in_source(raw: BaseSegment) -> tuple[int, int]:
        source = raw.pos_marker.source_slice
        return source.start, source.stop

    @staticmethod
    def was_moved(line: "Waiting") -> bool:
        """Whether another rule's fix moved this line's first word here.

        For example, LT03 moves ``=`` past a comment to the next line. The word
        keeps its old position, so a new indent before it would get a position
        which runs backwards, and SQLFluff would write the comment twice. The next
        ``sqlfluff fix`` can lay out the line.
        """
        here, before = line.seg.pos_marker, line.newline
        if not before or here.templated_file.source_str == str(here.templated_file):
            return False  # Without a template, SQLFluff writes it correctly.
        return here.templated_slice.start < before.pos_marker.templated_slice.start

    @staticmethod
    def find_off(root: BaseSegment) -> list[slice]:
        """Find the parts of this render where SQLFluff's source positions are wrong.

        SQLFluff 4.6.1 renders a file again to show a branch which is not
        taken. If that ``if`` is inside a loop, the later passes of the loop, or
        the code after a loop which runs zero times, get source positions which
        are a few characters off. A piece of plain text there no longer has the
        same text in the source and in the rendered file. Such a part ends at
        the next piece which has, after a tag which ends where a tag ends.

        A fix in such a part damages the code, even if the token's own text is
        right by chance: SQLFluff writes the whole clause at the wrong place.
        """
        file = root.pos_marker.templated_file if root.pos_marker else None
        if file is None:
            return []
        rendered = str(file)
        parts: list[slice] = []
        start: int | None = None
        closed = True
        for piece in file.sliced_file:
            source = file.source_str[piece.source_slice]
            here = piece.templated_slice
            if piece.slice_type != "literal":
                closed = not source or source.endswith("}")
            elif len(source) != len(rendered[here]) or not source:
                continue  # Not a plain copy, e.g. spaces which ``-%}`` removed.
            elif source != rendered[here]:
                start = here.start if start is None else start
            elif start is not None and closed:
                parts.append(slice(start, here.start))
                start = None
        if start is not None:
            parts.append(slice(start, len(rendered) + 1))
        return parts

    def misplaced(self, seg: BaseSegment | None) -> bool:
        """Whether SQLFluff's position for this token can't be right.

        A token which comes straight from the source has the same text there
        and in the rendered file. There are two cases where it hasn't, and a
        fix to such a token damages the code:

        - SQLFluff 4.6.1 renders a file again to show a branch which is not
          taken. If that ``if`` is inside a loop, the later passes of the loop,
          or the code after a loop which runs zero times, get source positions
          which are a few characters off, and a fix there cuts a word in two
          (``fr  om``).
        - Another rule's fix removed the code beside these spaces, in this same
          run, and SQLFluff now counts that code as part of the spaces.

        In the first case the token's own text can be right by chance, for
        example a line break which lands on another line break. So ask first
        whether the token is in a part of the render where positions are off.
        """
        if seg is None:
            return False
        rendered = seg.pos_marker.templated_slice
        # A tag where such a part starts is still before it.
        at = rendered.start - is_zero_slice(rendered)
        if any(part.start <= at and rendered.start < part.stop for part in self.off):
            return True
        if not seg.pos_marker.is_literal():
            return False
        source = seg.pos_marker.source_slice
        if is_zero_slice(source):
            return False  # Made by a fix.
        file = seg.pos_marker.templated_file
        text = file.source_str[source]
        if text != str(file)[seg.pos_marker.templated_slice]:
            return True
        return not seg.raw.strip() and bool(text.strip())

    def code_removed(self, *segs: BaseSegment | None) -> bool:
        """Whether a fix removed code from between tokens which follow each other.

        For example, CV11 turns ``CAST(b AS INT)`` into ``b::INT``. If the line
        starts with ``CAST(``, new spaces before it would take the position of
        the old spaces and of ``CAST(``. SQLFluff would then write only one of
        the two fixes, and leave ``b AS INT)``. The next ``sqlfluff fix`` can
        lay out the line.
        """
        found = [seg for seg in segs if seg is not None]
        for one, two in pairwise(found):
            file = one.pos_marker.templated_file
            start = one.pos_marker.source_slice.stop
            if not file.source_str[start : two.pos_marker.source_slice.start].strip():
                continue
            if file.source_str == str(file):
                return False  # Without a template, SQLFluff writes it correctly.
            # It also writes a segment with no Jinja in it as one piece.
            inside = one.pos_marker.templated_slice.start
            return not any(
                step.segment.pos_marker.is_literal()
                and step.segment.pos_marker.templated_slice.start <= inside
                for step in self.root.path_to(two)
            )
        return False

    def is_unsafe(self, line: "Waiting") -> bool:
        if self.was_moved(line):
            return True
        if any(self.misplaced(seg) for seg in (line.seg, line.space, line.newline)):
            return True
        if self.code_removed(line.newline, line.space, line.seg):
            return True
        if line.space:
            return id(line.space) in self.unsafe
        return id(line.seg) in self.unsafe or id(line.newline) in self.unsafe

    @staticmethod
    def is_made(space: BaseSegment) -> bool:
        """Whether a template made this space, so the source doesn't have it.

        SQLFluff calls a macro's first space literal, but then its position in the
        source ends before it starts.
        """
        source = space.pos_marker.source_slice
        return not space.pos_marker.is_literal() or source.start > source.stop

    def after_tag(self, space: BaseSegment) -> bool:
        """Whether this space is after a tag, and not the indent of its line.

        After the first copy of a loop, ``{% for x in y %}  -- note`` renders
        without its tag, so the two spaces look like an indent.
        """
        source = space.pos_marker.source_slice
        if is_zero_slice(source) or (
            self.newline and is_zero_slice(self.newline.pos_marker.source_slice)
        ):
            return False  # Another rule made this line.
        before = space.pos_marker.templated_file.source_str[: source.start]
        line = before.rsplit("\n", 1)[-1].rstrip()
        return line.endswith("%}") and not self.ends_line(space)

    def old_indent(self, space: BaseSegment | None) -> int:
        return len(space.raw.expandtabs(self.indent)) if space else 0

    def move(self, text: str) -> None:
        """Move past some source text."""
        if "\n" in text:
            self.col = len(text.rsplit("\n", 1)[1])
        else:
            assert self.col is not None
            self.col += len(text)

    def advance(self, seg: BaseSegment) -> None:
        """Move past a token. Templated code counts by its source text."""
        assert seg.pos_marker
        if seg.pos_marker.is_literal():
            self.last_source = None
            self.move(seg.raw)
        elif not same_source(seg.pos_marker.source_slice, self.last_source):
            self.last_source = seg.pos_marker.source_slice
            self.move(seg.pos_marker.source_str())

    @staticmethod
    def key(newline: BaseSegment | None) -> int:
        """Where a line starts in the source. This says which line it is.

        Use the newline before the line, because the position of a word can
        change when another rule edits it in a loop.
        """
        return newline.pos_marker.source_slice.stop if newline else 0

    def decide(self, key: int, target: int | None) -> int | None:
        """Follow earlier renders, and earlier copies of a line in a loop."""
        if key in self.settled:
            return self.settled[key]
        if any(block.loops for block in self.blocks):
            if key in self.loop_lines:
                return self.loop_lines[key]
            if target is None:
                return self.known.get(key)
        return target

    def set_indent(self, line: Waiting, target: int | None, keep: bool = False) -> int:
        """Put a line at a column, and return the column it really has.

        With no target, another copy of the line can still decide, unless this
        copy wants to keep the line where it is.
        """
        seg, space = line.seg, line.space
        old = self.old_indent(space)
        key = self.key(line.newline)
        target = self.decide(key, target)
        if target is None and not keep:
            return old
        # No copy or later render of an unsafe line should move it either. But a
        # line which is in its place is decided, so that other renders agree.
        # In its place means its exact spaces: a tab may be as wide, but a fix
        # would still rewrite it.
        in_place = target is not None and (space.raw if space else "") == " " * target
        stays = target is None or (not in_place and self.is_unsafe(line))
        if target and not in_place and space and is_empty_tag(seg):
            # SQLFluff can delete the indent before a tag with no output, but it
            # can't change it.
            stays = True
        column = STAY if stays else target
        if any(block.loops for block in self.blocks):
            self.loop_lines.setdefault(key, column)
        # Lines made by another rule's fix can share a position. Forget those.
        if self.lines.setdefault(key, column) != column:
            self.lines[key] = None
        if column == STAY:
            return old
        want = " " * column
        if (space.raw if space else "") == want:
            return column
        fixes = []
        if space and line.newline and self.uneven(line):
            fixes.append(LintFix.delete(line.newline))
            edit = [NewlineSegment(line.newline.raw)]
            edit += [WhitespaceSegment(want)] if want else []
            fix = LintFix.replace(space, edit)
        elif space is None:
            if seg.pos_marker.is_literal() and not seg.is_meta:
                fix = LintFix.create_before(seg, [WhitespaceSegment(want)])
            elif line.newline:
                fix = LintFix.create_after(line.newline, [WhitespaceSegment(want)])
            else:
                return old
        elif want:
            fix = LintFix.replace(space, [WhitespaceSegment(want)])
        else:
            fix = LintFix.delete(space)
        self.results.append(
            LintResult(
                anchor=seg,
                fixes=[*fixes, fix],
                description=f"River layout: expected this line to start in column "
                f"{column + 1}, found column {old + 1}.",
            )
        )
        return column

    def uneven(self, line: Waiting) -> bool:
        """Whether another rule's new line break needs tidying in a loop.

        When a rule turns a space into a newline and an indent, either of the two
        can take the source position of the space. If that differs between the
        copies of a line, SQLFluff writes the indent twice. Here the newline didn't
        take it, so the new indent would. Make the newline again, so that it does.
        """
        return bool(
            line.newline
            and any(block.loops for block in self.blocks)
            and is_zero_slice(line.newline.pos_marker.source_slice)
            and self.key(line.newline) < line.seg.pos_marker.source_slice.start
        )

    def flush_waiting(self, target: int | None) -> None:
        for line in self.waiting:
            self.set_comment(line, target)
        self.waiting = []

    def set_comment(self, line: Waiting, target: int | None) -> int:
        """Place a comment. The rest of a block comment moves with its first line."""
        old = self.old_indent(line.space)
        if id(line.seg) not in self.inside:
            new = self.set_indent(line, target)
            self.shift = new - old
            return new
        return self.set_indent(line, max(0, old + self.shift))

    def wait(self, seg: BaseSegment) -> None:
        self.waiting.append(Waiting(self.lead or seg, self.space, self.newline))
        self.space = self.lead = None
        self.lead_width = 0
        self.lead_skips = False

    def begin_line(self, seg: BaseSegment, target: int | None) -> None:
        """Place the first code of a line, and the lines which wait for it."""
        if self.lead_skips:
            # Another render shows code before this. Let that one decide. In a
            # loop, that can be a later copy of this line.
            target = self.known.get(self.key(self.newline))
            if target == STAY:
                target = None
        if target is not None:
            target = max(target - self.pull, 0)
        self.pull = 0
        self.flush_waiting(target)
        line = Waiting(self.lead or seg, self.space, self.newline)
        if id(seg) in self.inside:
            put = self.set_comment(line, target)
        elif target is None and not self.lead_skips:
            # Leaving the line alone is a decision too. Other copies follow it.
            put = self.set_indent(line, None, keep=True)
        else:
            put = self.set_indent(line, target)
        if target is not None:
            for block in self.blocks:
                if block.col is None:
                    block.col = put
        self.col = put + self.lead_width
        self.last_source = self.space = self.lead = None
        self.lead_width = 0
        self.lead_skips = False

    def end_line(self) -> None:
        if self.lead:
            # This copy of the line has no code, but another one has.
            self.set_indent(Waiting(self.lead, self.space, self.newline), None)
        self.col = self.last_source = self.space = self.lead = None
        self.lead_width = 0
        self.pull = 0
        self.lead_skips = False

    def place(self, seg: BaseSegment, target: int | None) -> None:
        """Place one raw token. The target only matters at the start of a line."""
        if seg.is_type("placeholder"):
            self.place_tag(seg)
            return
        if seg.is_meta or id(seg) in self.joined:
            return
        if seg.is_type("newline", "whitespace") and self.is_made(seg):
            # Made by a template, so it isn't a line or an indent in the source.
            if self.col is None:
                if self.starts_macro(seg):
                    return  # The macro's first code places this line.
                self.begin_line(seg, None)
            self.advance(seg)
            return
        if seg.is_type("newline"):
            self.end_line()
            self.newline = seg
            return
        if seg.is_type("whitespace"):
            if self.col is not None:
                self.advance(seg)
            elif self.lead or self.after_tag(seg):
                self.lead = self.lead or seg
                self.lead_width += len(seg.raw)
            else:
                self.space = seg
            return
        if seg.is_type("comment"):
            if self.in_block:
                self.inside.add(id(seg))
            elif self.col is not None:
                self.shift = 0
            if self.in_block or seg.raw.startswith("/*"):
                self.in_block = not seg.raw.rstrip().endswith("*/")
        if self.col is None:
            if seg.is_type("comment") and self.ends_line(seg):
                self.wait(seg)
                return
            self.begin_line(seg, target)
        self.advance(seg)

    def place_tag(self, seg: BaseSegment) -> None:
        """Place a Jinja tag, or source text which this render leaves out.

        A tag on its own line goes in the column of the code it holds. It does
        not indent that code, because then the river would not be straight.
        """
        kind = seg.block_type
        text = seg.pos_marker.source_str()
        alone = (
            self.col is None
            and self.lead is None
            and kind not in ("literal", "skipped_source")
            and self.ends_line(seg)
        )
        if kind == "skipped_source" and "\n" in text:
            # Another render shows the code here. Let that one decide.
            self.flush_waiting(None)
        if kind in ("block_mid", "block_end") and self.blocks:
            # The end of a branch goes in the column where the branch began.
            block = self.blocks[-1]
            if alone:
                self.flush_waiting(block.col)
                self.set_indent(Waiting(seg, self.space, self.newline), block.col)
            if kind == "block_end":
                self.blocks.pop()
            block.col = None
        if kind == "block_start":
            self.blocks.append(Block(loops=seg.block_uuid in self.loops))
        if alone:
            if kind == "templated":
                # An empty macro or variable, or a set tag. SQLFluff can't change the
                # indent of such a line, so leave it.
                self.space = None
            elif kind not in ("block_mid", "block_end"):
                self.wait(seg)
            return
        if self.col is not None:
            self.move(text)
        elif "\n" in text:
            if kind in ("literal", "skipped_source"):
                # It ends this line. The next code is on a line whose indent we
                # can't reach, because it isn't rendered.
                self.end_line()
                self.flush_waiting(None)
            else:
                # A tag of several lines, with code after it.
                self.begin_line(seg, None)
            self.move(text)
        else:
            self.lead = self.lead or seg
            self.lead_width += len(text)
            self.lead_skips = self.lead_skips or kind == "skipped_source"

    def start(self, target: int | None) -> int:
        """The column where the next token will be."""
        if self.col is not None:
            return self.col
        target = self.decide(
            self.key(self.newline), None if self.lead_skips else target
        )
        if target in (None, STAY) or id(self.space) in self.unsafe:
            target = self.old_indent(self.space)
        return target + self.lead_width

    # --- Looking ahead ---

    def ends_line(self, seg: BaseSegment) -> bool:
        for nxt in self.raws[self.index[id(seg)] + 1 :]:
            if nxt.is_type("whitespace"):
                continue
            if nxt.is_type("placeholder"):
                # Source text which isn't rendered can also end the line.
                return nxt.pos_marker.source_str().lstrip(" \t").startswith("\n")
            return nxt.is_type("newline") and nxt.pos_marker.is_literal()
        return True

    def starts_macro(self, seg: BaseSegment) -> bool:
        """Whether a template made this space, and then some code.

        Many dbt macros start with a newline.
        """
        if not seg.is_type("newline", "whitespace") or not self.is_made(seg):
            return False
        for nxt in self.raws[self.index[id(seg)] + 1 :]:
            if nxt.is_type("newline", "whitespace") and self.is_made(nxt):
                continue
            return nxt.is_code and not nxt.pos_marker.is_literal()
        return False

    def try_join(self, newline: BaseSegment) -> None:
        """Pull a clause's first item up beside its keyword, if it fits."""
        idx = self.index[id(newline)]
        spaces = []
        nxt = idx + 1
        while nxt < len(self.raws) and self.raws[nxt].is_type("whitespace"):
            spaces.append(self.raws[nxt])
            nxt += 1
        if nxt == len(self.raws):
            return
        if self.raws[nxt].is_type(
            "newline", "comment", "placeholder"
        ) and not self.starts_macro(self.raws[nxt]):
            return
        if self.col is None or id(newline) in self.unsafe:
            return
        col = self.col
        before = idx - 1
        if self.raws[before].is_type("whitespace"):
            spaces.append(self.raws[before])
            col -= len(self.raws[before].raw)
            before -= 1
        prev = self.raws[before]
        if prev.is_type("comment", "placeholder"):
            return
        if not all(s.pos_marker.is_literal() for s in [newline, *spaces]):
            return
        # The words on each side too: a newline a few characters off can
        # still land on another newline.
        if any(self.misplaced(s) for s in [prev, newline, *spaces, self.raws[nxt]]):
            return
        if self.code_removed(*self.raws[before : nxt + 1]):
            return
        length = col + 1
        last = None
        for seg in self.raws[nxt:]:
            text = seg.raw
            if not seg.pos_marker.is_literal() or seg.is_type("placeholder"):
                source = seg.pos_marker.source_slice
                text = "" if same_source(source, last) else seg.pos_marker.source_str()
                last = source
            length += len(text.split("\n", 1)[0])
            if "\n" in text:
                break
        if 0 < self.max_line_length < length:
            return
        self.joined.update(id(s) for s in [newline, *spaces])
        self.results.append(
            LintResult(
                anchor=prev,
                fixes=[LintFix.replace(newline, [WhitespaceSegment(" ")])]
                + [LintFix.delete(s) for s in spaces],
                description=f"River layout: '{prev.raw}' should have its first "
                "item on the same line.",
            )
        )
        self.col = col + 1

    # --- Walking the tree ---

    def walk_file(self, root: BaseSegment) -> None:
        self.walk_statements(root)
        self.flush_waiting(0)

    def walk_statements(self, parent: BaseSegment) -> None:
        for child in parent.segments:
            if child.is_type("batch"):  # T-SQL and Oracle.
                self.walk_statements(child)
            elif child.is_type("statement"):
                body = [seg for seg in child.segments if not seg.is_meta]
                known = bool(body) and body[0].is_type(*QUERIES)
                self.walk(child, Frame(text=0) if known else KEEP)
            else:
                self.walk(child, Frame(text=0) if child.is_type("comment") else KEEP)

    def keep(self, seg: BaseSegment) -> None:
        for raw in seg.raw_segments:
            self.place(raw, None)

    def walk(self, seg: BaseSegment, frame: Frame) -> None:
        if seg.is_raw():
            self.place(seg, self.raw_target(seg, frame))
        elif seg.is_type("statement") and "unparsable" in seg.descendant_type_set:
            self.keep(seg)
        elif seg.is_type(*QUERIES):
            self.walk_query(seg, frame)
        elif seg.is_type("bracketed"):
            self.walk_bracketed(seg.segments, frame)
        elif seg.is_type("case_expression"):
            self.walk_case(seg, frame)
        elif seg.is_type("join_clause") and frame.river is not None:
            self.walk_join(seg, frame)
        elif seg.is_type("join_on_condition") and frame.river is not None:
            self.walk_on(seg, frame)
        elif seg.is_type(*CONFLICT) and frame.river is not None:
            self.walk_conflict(seg, frame)
        else:
            self.walk_all(seg.segments, frame)

    def walk_all(self, segs: Sequence[BaseSegment], frame: Frame) -> None:
        """Walk some siblings.

        Brackets made by another rule's fix (e.g. ST02's ``coalesce(...)``) are
        loose tokens until the file is parsed again. Group them here, so the
        layout is the same before and after that.
        """
        idx = 0
        while idx < len(segs):
            end = self.loose_bracket_end(segs, idx)
            if end is None:
                self.walk(segs[idx], frame)
                idx += 1
            else:
                self.walk_bracketed(segs[idx : end + 1], frame)
                idx = end + 1

    @staticmethod
    def loose_bracket_end(segs: Sequence[BaseSegment], idx: int) -> int | None:
        if not segs[idx].is_type("start_bracket"):
            return None
        depth = 0
        for pos in range(idx, len(segs)):
            depth += segs[pos].is_type("start_bracket")
            depth -= segs[pos].is_type("end_bracket")
            if not depth:
                return pos
        return None

    def raw_target(self, seg: BaseSegment, frame: Frame) -> int | None:
        if frame.text is None:
            return None
        if (
            frame.river is not None
            and seg.is_type("keyword")
            and seg.raw_upper in INNER_CLAUSES
            and self.word_before(seg) != "WITH"  # BigQuery's WITH OFFSET.
        ):
            return self.at_river(seg, frame)
        if seg.is_type("comma"):
            if frame.comma is not None:
                return frame.comma
            return max(frame.text - 2, frame.base)
        if (
            frame.logic is not None
            and seg.is_type("binary_operator")
            and seg.raw_upper in ("AND", "OR")
        ):
            return frame.logic - len(seg.raw)
        return frame.text

    def word_before(self, seg: BaseSegment) -> str:
        idx = self.index[id(seg)] - 1
        while idx >= 0 and not self.raws[idx].is_code:
            idx -= 1
        return self.raws[idx].raw_upper if idx >= 0 else ""

    @staticmethod
    def at_river(word: BaseSegment, frame: Frame) -> int:
        """Where a keyword starts so that it ends at the river."""
        assert frame.river is not None
        if frame.join is not None:
            return frame.join
        return max(frame.base, frame.river - len(word.raw))

    def walk_query(self, seg: BaseSegment, outer: Frame) -> None:
        base = self.start(outer.text)
        if self.col is None:
            # Tags before the first word: the line starts that much earlier.
            self.pull = self.lead_width
        river = base + RIVER
        text = base if seg.is_type(*OUTER_QUERIES) else river + 1
        frame = Frame(text=text, base=base, river=river)
        # A CTE or a nested query has no river of its own: only its content has.
        plain = replace(frame, river=None)
        after_keyword = False
        first = True
        for child in seg.segments:
            if child.is_raw():
                if child.is_type("keyword"):
                    target = text if after_keyword else self.at_river(child, frame)
                    self.place(child, base if first else target)
                    after_keyword, first = True, False
                else:
                    self.walk(child, plain)
                    if child.is_code:
                        after_keyword = first = False
                continue
            if child.is_type(*CONFLICT):
                self.walk(child, frame)
            elif self.is_clause(child):
                self.walk_clause(child, frame)
            else:
                self.walk(child, plain)
            after_keyword = first = False

    @staticmethod
    def is_clause(seg: BaseSegment) -> bool:
        if seg.is_type("expression", "bracketed", "common_table_expression", *QUERIES):
            return False
        return bool(seg.raw_segments) and next(
            (raw.is_type("keyword") for raw in seg.raw_segments if raw.is_code), False
        )

    def walk_clause(self, seg: BaseSegment, query: Frame) -> None:
        assert query.river is not None
        is_select = seg.is_type("select_clause")
        frame = replace(
            query,
            text=query.river + 1,
            logic=None if is_select else query.river,
        )
        leading = True
        first = True
        item: int | None = None  # Where the first item starts.
        for child in seg.segments:
            if leading and not first and item is None and self.before_item(child):
                item = self.col
            if not leading:
                self.walk(child, frame)
            elif child.is_type("newline") and not first:
                self.try_join(child)
                self.place(child, None)
            elif child.is_type("keyword", "select_clause_modifier"):
                for raw in child.raw_segments:
                    target = self.at_river(raw, query) if first else frame.text
                    self.place(raw, target)
                    first = first and not raw.is_code
            elif first and not child.is_raw():
                # The keyword is wrapped in another segment.
                self.walk_clause(child, query)
                leading = False
            else:
                if child.is_code:
                    leading = False
                    if self.col is not None and not is_select:
                        frame = replace(frame, text=item or self.col)
                self.walk(child, frame)

    def walk_join(self, seg: BaseSegment, outer: Frame) -> None:
        assert outer.river is not None
        text = outer.river + 1
        word = next((raw.raw_upper for raw in seg.raw_segments if raw.is_code), "")
        # With "text", a plain JOIN still ends at the river, as in sqlstyle.guide.
        hangs = self.join_position == "text" and word != "JOIN"
        outer = replace(outer, join=text if hangs else None)
        frame = replace(outer, text=text, logic=None)
        first = True
        after_keyword = False
        for child in seg.segments:
            if child.is_type("keyword"):
                if first or child.raw_upper == "USING":
                    self.place(child, self.at_river(child, outer))
                else:
                    self.place(child, frame.text)
                first, after_keyword = False, True
            elif child.is_type("newline") and after_keyword:
                self.try_join(child)
                self.place(child, None)
            else:
                self.walk(child, frame)
                if child.is_code:
                    after_keyword = False

    def walk_on(self, seg: BaseSegment, outer: Frame) -> None:
        assert outer.river is not None
        frame = outer
        after_keyword = False
        for child in seg.segments:
            if child.is_type("keyword") and frame is outer:
                target = self.at_river(child, outer)
                end = self.start(target) + len(child.raw)
                self.place(child, target)
                # A leading AND ends where ON ends, or starts after a hanging ON.
                logic = end if outer.join is None else None
                frame = replace(outer, text=end + 1, logic=logic)
                after_keyword = True
            elif child.is_type("newline") and after_keyword:
                self.try_join(child)
                self.place(child, None)
            else:
                self.walk(child, frame)
                if child.is_code:
                    after_keyword = False

    def walk_conflict(self, seg: BaseSegment, query: Frame) -> None:
        """Place ``DO UPDATE SET ... WHERE ...``, which has clauses of its own."""
        assert query.river is not None
        text = query.river + 1
        frame = replace(query, text=text, logic=query.river)
        leading = False
        item: int | None = None  # Where the first item starts.
        for child in seg.segments:
            if child.is_type("keyword"):
                clause = child.raw_upper in CONFLICT_CLAUSES
                self.place(child, self.at_river(child, query) if clause else text)
                leading, item = clause and child.raw_upper != "ON", None
                continue
            if leading and child.is_type("newline"):
                self.try_join(child)
            if leading and item is None and self.before_item(child):
                item = self.col
            if leading and child.is_code:
                leading = False
                frame = replace(frame, text=item or self.col or text)
            self.walk(
                child, replace(query, text=text) if child.is_type(*CONFLICT) else frame
            )

    def before_item(self, seg: BaseSegment) -> bool:
        """Whether the item starts here in the source, though its code is later."""
        return seg.is_type("placeholder") or self.starts_macro(seg)

    def walk_bracketed(self, segs: Sequence[BaseSegment], outer: Frame) -> None:
        opening, content, closing = segs[0], segs[1:-1], segs[-1]
        left = self.start(outer.text)
        self.place(opening, outer.text)
        if outer.text is None:
            inner, close = KEEP, None
        elif self.ends_line(opening) or self.only_comment_after(opening):
            close = outer.text
            text = close + self.indent
            inner = Frame(text=text, base=close)
        else:
            close = left
            inner = Frame(text=left + len(opening.raw), base=left)
        self.walk_all(content, inner)
        if self.col is None:
            # A comment belongs to the code above. A tag belongs to the bracket.
            waiting = self.waiting
            tag = next(
                (i for i, line in enumerate(waiting) if is_tag(line.seg)), len(waiting)
            )
            self.waiting = waiting[:tag]
            self.flush_waiting(None if self.lead_skips else inner.text)
            self.waiting = waiting[tag:]
        self.place(closing, close)

    def only_comment_after(self, seg: BaseSegment) -> bool:
        for nxt in self.raws[self.index[id(seg)] + 1 :]:
            if not nxt.is_type("whitespace"):
                return nxt.is_type("comment") and self.ends_line(nxt)
        return False

    def walk_case(self, seg: BaseSegment, outer: Frame) -> None:
        case = self.start(outer.text)
        when: int | None = None
        for child in seg.segments:
            if child.is_type("when_clause", "else_clause"):
                if when is None:
                    when = self.start(case)
                if outer.text is None:
                    self.walk(child, KEEP)
                    continue
                end = when + len("WHEN")
                frame = Frame(text=end + 1, base=when, logic=end)
                first = True
                for part in child.segments:
                    if first and part.is_type("keyword"):
                        self.place(part, when)
                        first = False
                    else:
                        self.walk(part, frame)
            elif child.is_type("keyword"):
                self.place(child, None if outer.text is None else case)
            else:
                self.walk(child, outer)
