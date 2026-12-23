"""Layouts drawn by hand first, then compared with the rule."""

import pytest
from sqlfluff.core import FluffConfig, Linter

CASES = {
    # The example in sqlfluff #1532.
    "issue_1532": """\
select a
     , b
     , count(*) as count
  from table1
 where cond1
   and cond2
 group by a, b
 order by count desc
""",
    "issue_1532_join": """\
select a
     , b
  from table1
  join table2 on table1.key1 = table2.key1
             and table1.key2 = table2.key2
 where cond1
""",
    # From sqlstyle.guide.
    "guide_join": """\
SELECT r.last_name
  FROM riders AS r
  JOIN bikes AS b
    ON r.bike_vin_num = b.vin_num
""",
    "guide_subquery": """\
SELECT r.last_name,
       (SELECT MAX(championship_date)
          FROM champions AS c
         WHERE c.last_name = r.last_name
           AND c.confirmed = 'Y') AS last_championship_year
  FROM riders AS r
 WHERE r.last_name IN
       (SELECT c.last_name
          FROM champions AS c
         WHERE c.confirmed = 'Y');
""",
    "guide_case": """\
SELECT CASE postcode
       WHEN 'BN1' THEN 'Brighton'
       WHEN 'EH1' THEN 'Edinburgh'
       END AS city
  FROM office_locations
 WHERE country = 'United Kingdom'
   AND opening_time BETWEEN 8 AND 9
    OR postcode IN ('EH1', 'BN1', 'NN1', 'KW1')
""",
    # The founder's question in sqlfluff #5379.
    "issue_5379": """\
WITH a AS (
    SELECT a,
           b, c
      FROM d
     RIGHT OUTER JOIN e
)
SELECT a,
       b,
       c1, c2,
       EXISTS (SELECT
                 FROM x
                WHERE z
              )
  FROM (
           SELECT *
             FROM foo
             LEFT OUTER JOIN q USING (x)
       )
  JOIN (
           SELECT * FROM r WHERE 1 = 1
       )
 WHERE f > 0
""",
    "update_and_union": """\
UPDATE test_table
   SET something = 'somevalue',
       other = 1
 WHERE id = 123;
SELECT a
  FROM b
 UNION ALL
SELECT c
  FROM d;
INSERT INTO t (
    a,
    b
)
VALUES (1, 2),
       (3, 4);
DELETE FROM t
 WHERE a = 1;
""",
    "case_and_comments": """\
-- header
SELECT a, -- one
       -- about the case
       CASE WHEN x = 1
             AND y = 2 THEN 'p'
            ELSE 'q'
       END AS z,
       coalesce(
           a,
           -- last
           b
           -- end
       ) AS c
  -- before from
  FROM t
""",
}


def lint(sql, fix=False, **core):
    config = FluffConfig(
        overrides={"dialect": "postgres", "rules": "River_RV01", **core}
    )
    config.set_value(
        ["templater", "jinja", "macros", "ref"],
        "{% macro ref(x) %}db.{{ x }}{% endmacro %}",
    )
    try:
        return Linter(config=config).lint_string(sql, fix=fix)
    except BaseException as err:
        if type(err).__name__ != "PanicException":
            raise
        # SQLFluff 4.6.1 with its Rust engine can't read a line where Jinja
        # splits one run of spaces into three or more pieces.
        pytest.skip(f"SQLFluff's Rust engine crashed on this file: {err}")


def flatten(sql):
    return "\n".join(line.strip() for line in sql.splitlines()) + "\n"


@pytest.mark.parametrize("name", CASES)
def test_layout_is_accepted(name):
    assert [v.desc() for v in lint(CASES[name]).get_violations()] == []


@pytest.mark.parametrize("name", CASES)
def test_layout_is_rebuilt(name):
    """Remove every indent; one fix should draw the layout again."""
    assert lint(flatten(CASES[name]), fix=True).fix_string()[0] == CASES[name]


def test_default_layout_is_converted():
    sql = (
        "SELECT\n    a,\n    b\nFROM foo\nLEFT JOIN bar\n    ON foo.id = bar.id\n"
        "WHERE\n    a = 1\n    AND b = 2\nGROUP BY\n    a,\n    b\n"
    )
    assert lint(sql, fix=True).fix_string()[0] == (
        "SELECT a,\n       b\n  FROM foo\n  LEFT JOIN bar\n    ON foo.id = bar.id\n"
        " WHERE a = 1\n   AND b = 2\n GROUP BY a,\n          b\n"
    )


TEXT_JOINS = {
    # Both from sqlstyle.guide.
    "named_joins": """\
SELECT r.last_name
  FROM riders AS r
       INNER JOIN bikes AS b
       ON r.bike_vin_num = b.vin_num
          AND b.engine_tally > 2

       INNER JOIN crew AS c
       ON r.crew_chief_last_name = c.last_name
          AND c.chief = 'Y';
""",
    "plain_join": CASES["guide_join"],
    "nested": """\
SELECT a
  FROM foo
       LEFT JOIN (
           SELECT b
             FROM bar
                  INNER JOIN baz
                  USING (id)
             JOIN qux
               ON qux.id = bar.id
              AND qux.c = 1
       ) AS n
       ON n.b = foo.a
 WHERE a = 1
""",
}


@pytest.mark.parametrize("name", TEXT_JOINS)
def test_joins_right_of_the_river(name):
    config = FluffConfig.from_string(
        "[sqlfluff]\ndialect = postgres\nrules = River_RV01\n"
        "[sqlfluff:rules:river.keywords]\njoin_position = text\n"
    )
    linter = Linter(config=config)
    sql = TEXT_JOINS[name]
    assert [v.desc() for v in linter.lint_string(sql).get_violations()] == []
    assert linter.lint_string(flatten(sql), fix=True).fix_string()[0] == sql


def test_block_comment_moves_as_one():
    sql = "SELECT a,\n /* x\n    y\n  z */\n b\n  FROM t\n"
    assert lint(sql, fix=True).fix_string()[0] == (
        "SELECT a,\n       /* x\n          y\n        z */\n       b\n  FROM t\n"
    )


def test_long_first_item_is_not_joined():
    sql = f"SELECT\n       {'x' * 70}\n  FROM t\n"
    assert lint(sql, fix=True, max_line_length=75).fix_string()[0] == sql


@pytest.mark.parametrize(
    "sql",
    [
        "CREATE TABLE t (\n  a int,\n      b int\n);\n",
        "SELECT 'one\n  two' AS a,\n       /* x\n y */ b\n  FROM t\n",
    ],
)
def test_left_alone(sql):
    assert lint(sql, fix=True).fix_string()[0] == sql


def test_brackets_made_by_another_rule():
    """ST02 writes coalesce(...) with loose brackets. One run should be enough."""
    sql = (
        "SELECT\n    CASE\n        WHEN (a % 400 = 0)\n            OR (a % 4 = 0)\n"
        "            THEN TRUE ELSE FALSE\n    END AS b\nFROM t\n"
    )
    config = FluffConfig(overrides={"dialect": "ansi", "rules": "River_RV01,ST02"})
    linter = Linter(config=config)
    one = linter.lint_string(sql, fix=True).fix_string()[0]
    assert "coalesce" in one
    assert linter.lint_string(one, fix=True).fix_string()[0] == one


JINJA = {
    "if": """\
select a
     , b
     {% if x %}
     , c
     {% else %}
     , d
     {% endif %}
  from t
 {% if false %}
 where a = 1
 {% endif %}
""",
    "for": """\
select a,
       {% for i in [1, 2, 3] %}
       sum(case
           when k = {{ i }} then v
           end) as s{{ i }},
       {% endfor %}
       b
  from t
""",
    "loop_commas": """\
{{ config(materialized='table') }}
{% set xs = ['p', 'q'] %}
-- about the query
with a as (
    select {{ xs[0] }},
           {% for x in xs %}
           {{ x }}{% if not loop.last %},{% endif %}
           {% endfor %}
      from {{ ref('t') }}
)
select *
  from a
""",
    "lead_tag": """\
select a
     {% for x in ['p', 'q', 'r'] %}
     {% if not loop.first %},{% else %},{% endif %} {{ x }}
     {% endfor %}
  from t
 where a
       {# note #}
       in (1, 2)
   {% if x %}
   -- why
   and b
   {% endif %}
   and c
""",
    "whole_clause": """\
{% if x %}
select a
  from t
{% else %}
select b
  from u
{% endif %}
""",
}


@pytest.mark.parametrize("name", JINJA)
def test_jinja_is_accepted(name):
    assert [v.desc() for v in lint(JINJA[name]).get_violations()] == []


@pytest.mark.parametrize("name", JINJA)
def test_jinja_is_rebuilt(name):
    one = lint(flatten(JINJA[name]), fix=True).fix_string()[0]
    assert one == JINJA[name]


def test_trimmed_jinja_lines_stay():
    """An indent which Jinja trims is not in the rendered file. Leave it."""
    sql = (
        "select a,\n       {% for x in ['p', 'q'] -%}\n   {{ x }},\n"
        "   {%- endfor %}\n       b\n  from t\n"
    )
    assert lint(sql, fix=True).fix_string()[0] == sql


@pytest.mark.parametrize(
    "sql",
    [
        # The line after the block means something else in each render.
        (
            "INSERT INTO t (\n    {% if 0 %}\n    SELECT *\n    {% endif %}\n"
            "      FROM table1\n);\n"
        ),
        "SELECT\n    {% if 0 %}\n    0\n  UNION ALL\n    {% endif %}\n    SELECT 1\n",
        # Only some copies of this line in the loop have code.
        (
            "select\n  {% for p in ['a', 'b', 'c'] %}\n"
            "        {% if not loop.first %} , {% endif %}\n     {{ p }}\n"
            "  {% endfor %}\nfrom t\n"
        ),
    ],
)
def test_renders_agree(sql):
    """Runs after the first change nothing."""
    one = lint(sql, fix=True, dialect="bigquery").fix_string()[0]
    assert lint(one, fix=True, dialect="bigquery").fix_string()[0] == one
    assert lint(one, dialect="bigquery").get_violations() == []


def test_kept_line_in_a_loop_does_not_creep():
    """A query in a statement we don't know starts where its author put it."""
    sql = (
        "set (a, b) = (\n    {% for i in [1, 2] %}\n    SELECT\n    {% endfor %}\n"
        "        max(c), min(d)\n    from t\n);\n"
    )
    # CP01 edits a copy of the keyword, which changes its position.
    for rules in ("River_RV01", "River_RV01,CP01"):
        core = {"dialect": "snowflake", "rules": rules}
        one = lint(sql, fix=True, **core).fix_string()[0]
        assert "\n    select" in one.lower()
        assert lint(one, fix=True, **core).fix_string()[0] == one


@pytest.mark.parametrize(
    "sql",
    [
        "CREATE TABLE t (\n\ta int,\n\tb int\n);\n",
        "CREATE TABLE t (\n\ta int,\n{% if 0 %}\n\tc int,\n{% endif %}\n\tb int\n);\n",
    ],
)
def test_tabs_outside_queries_stay(sql):
    config = FluffConfig(overrides={"dialect": "postgres", "rules": "River_RV01"})
    linter = Linter(config=config)
    for _ in range(2):  # The same linter can see the same file again.
        assert linter.lint_string(sql, fix=True).fix_string()[0] == sql


def test_space_after_the_keyword():
    sql = "select \n    a,\n    b\nfrom t\n"
    assert lint(sql, fix=True).fix_string()[0] == "select a,\n       b\n  from t\n"


def test_tag_before_a_closing_bracket():
    """The tag holds the bracket, but a comment belongs to the code above."""
    sql = """\
with a as (
    select x
      from t
    -- the end of a

{% if true %}

), b as (
    select y
      from t

{% endif %}
)
select *
  from a
"""
    assert lint(flatten(sql), fix=True).fix_string()[0] == sql


def test_line_broken_by_another_rule_in_a_loop():
    """LT05 breaks the same line in each copy, but not in the same way."""
    sql = (
        "select\n    a\n    {% for s in ['x', 'y'] %}\n    , count(distinct case "
        "when lower(long_column_name) = '{{ s }}' then long_identifier end) as "
        "c_{{ s }}\n    {% endfor %}\nfrom t\n"
    )
    rules = "LT01,LT05,River_RV01"
    one = lint(sql, fix=True, rules=rules).fix_string()[0]
    assert "distinct case\n                    when\n" in one
    assert lint(one, fix=True, rules=rules).fix_string()[0] == one


OTHER_DIALECTS = {
    "upsert": (
        "postgres",
        """\
insert into audit (id, note, at)
values (1, 'x', now())
    on conflict (id) do update
   set note = excluded.note,
       at = excluded.at
 where audit.at < excluded.at
   and audit.id > 0
returning id;
""",
    ),
    "offset": (
        "postgres",
        "select a\n  from t\n order by a\n limit 10\noffset 5;\n",
    ),
    "fetch": (
        "tsql",
        "select a\n  from t\n order by a\noffset 5 rows\n fetch next 10 rows only;\n",
    ),
    "upsert_sqlite": (
        "sqlite",
        """\
insert into t (a, b)
values (1, 2)
    on conflict (a)
 where c = 1
    do update
   set a = 1,
       b = 2
 where t.a < 3
   and t.b = 1;
""",
    ),
    "with_offset": (
        "bigquery",
        "select a\n  from unnest(x) as a with\n       offset as b;\n",
    ),
    "connect_by": (
        "snowflake",
        "select a\n  from t\n start with a = 1\nconnect by prior a = b\n order by a;\n",
    ),
}


@pytest.mark.parametrize("name", OTHER_DIALECTS)
def test_clauses_of_other_dialects(name):
    dialect, sql = OTHER_DIALECTS[name]
    assert lint(flatten(sql), fix=True, dialect=dialect).fix_string()[0] == sql


TEXT_AFTER_TAG = [
    (
        "select a,\n{}{{% for c in ['x', 'y'] %}}  -- one per status\n"
        "sum({{{{ c }}}}) as {{{{ c }}}},\n{}{{% endfor %}}\nb\nfrom t\n"
    ),
    (
        "select a,\n{}{{% for c in ['x', 'y'] %}}   {{{{ c }}}},\n{}{{% endfor %}}\n"
        "b\nfrom t\n"
    ),
    (
        "select a\nfrom t\nwhere b = 1\n{}{{% for c in ['x', 'y'] %}} and {{{{ c }}}} = 1\n"
        "{}{{% endfor %}}\norder by 1\n"
    ),
    (
        "select a\nfrom t\nwhere\n{}{{% if flag %}}  -- full load\na = 1\n{}{{% else %}}\n"
        "a = 2\n{{% endif %}}\n"
    ),
]


@pytest.mark.parametrize("indent", ["", "    ", "            "])
@pytest.mark.parametrize("sql", TEXT_AFTER_TAG)
def test_text_after_a_tag(sql, indent):
    """One run is enough, and then lint finds nothing."""
    sql = sql.format(indent, indent)
    one = lint(sql, fix=True).fix_string()[0]
    assert one.split() == sql.split()
    assert lint(one, fix=True).fix_string()[0] == one
    assert lint(one).get_violations() == []


def test_space_after_a_tag_stays():
    """It isn't an indent, also where a loop renders it without its tag."""
    sql = (
        "{% for c in ['x', 'y'] %}  -- one per table\n"
        "select a from {{ c }};\n{% endfor %}\n"
    )
    assert lint(sql, fix=True).fix_string()[0] == sql


def test_macro_which_starts_with_a_newline():
    """The first word which the macro makes says where the line goes."""
    macro = "{% macro m(x) %}\n  {{ x }}\n{% endmacro %}\n"
    sql = """\
select {{ m('a') }} as b,
       {{ m('c') }}
     {{ m(', d') }}
  from t
 {{ m('where e = 1') }}
   and {{ m('f') }} = 1
 group by {{ m('a') }},
          c
"""
    assert lint(macro + flatten(sql), fix=True).fix_string()[0] == macro + sql


def test_upsert_with_a_macro():
    macro = "{% macro m(x) %}\n  {{ x }}\n{% endmacro %}\n"
    sql = """\
insert into t (a, b)
values (1, 2)
    on conflict (a) do update
   set {{ m('a') }} = 1,
       b = 2;
"""
    assert lint(macro + flatten(sql), fix=True).fix_string()[0] == macro + sql


def test_indented_tsql_moves_to_the_first_column():
    sql = "    select a\n    from t;\n"
    fixed = lint(sql, fix=True, dialect="tsql").fix_string()[0]
    assert fixed == "select a\n  from t;\n"


SPACED = "{% macro sp(x) %} {{ x }} {% endmacro %}\n"
SPLIT_SPACES = [
    # A macro's output starts with a space.
    (
        "select\n    id,\n    {{% if true %}}\n{}{{{{ sp('q') }}}} as s,\n    {{% endif %}}\n"
        "    b\nfrom t\n"
    ),
    (
        "select\n    id,\n    {{% for c in ['x', 'y'] %}}\n{}{{{{ sp(c) }}}} as s{{{{ c }}}},\n"
        "    {{% endfor %}}\n    b\nfrom t\n"
    ),
    # A comment or a tag, a space, and another tag.
    (
        "select a,\n    {{% for c in ['x', 'y'] %}}\n    {{{{ c }}}},\n"
        "{}/* z */ {{% endfor %}}\n    b\nfrom t\n"
    ),
    (
        "select a,\n    {{% for c in ['x', 'y'] %}}\n    {{{{ c }}}},\n"
        "{}{{# z #}} {{% endfor %}}\n    b\nfrom t\n"
    ),
    (
        "select a,\n{}{{% for c in ['x', 'y'] %}} \n    {{{{ c }}}},\n    {{% endfor %}}\n"
        "    b\nfrom t\n"
    ),
]


@pytest.mark.parametrize("indent", [0, 1, 4, 7, 13, 14, 15, 17, 19, 24])
@pytest.mark.parametrize("sql", SPLIT_SPACES)
def test_split_spaces(sql, indent):
    """SQLFluff can lose code beside these, so the fix must not come near them."""
    sql = SPACED + sql.format(" " * indent)
    one = lint(sql, fix=True).fix_string()[0]
    assert one.split() == sql.split()
    assert lint(one, fix=True).fix_string()[0] == one
    assert lint(one).get_violations() == []


def test_spaced_macro_is_measured_once():
    sql = """\
select case when {{ sp('w') }} = 10 then 1 else 2 end as k10,
       b
  from t
"""
    assert lint(SPACED + flatten(sql), fix=True).fix_string()[0] == SPACED + sql
    split = SPACED + sql.replace("select case", "select\n    case")
    assert lint(split, fix=True).fix_string()[0] == SPACED + sql


@pytest.mark.parametrize(
    "before,after",
    [
        ("{% if true %}\n", "{% endif %}\n"),
        ("{# why -#}\n", ""),
        ("{% set q = 1 -%}\n", ""),
        ("", ""),
    ],
)
def test_operator_moved_by_another_rule(before, after):
    """LT03 moves the ``=`` past the comment. The comment must not appear twice."""
    sql = f"select a\nfrom t\nwhere b = 1\n{before}and a = -- note\n  1\n{after}"
    config = {"rules": "LT03,river.keywords"}
    one = lint(sql, fix=True, **config).fix_string()[0]
    assert sorted(one.split()) == sorted(sql.split())
    two = lint(one, fix=True, **config).fix_string()[0]
    assert "and a -- note\n       = 1\n" in two
    assert lint(two, **config).get_violations() == []


UNION = """\
{% for c in ['x', 'y'] %}
    {% if not loop.first %} union all {% endif %}
select a,
       b
  from {{ c }}
 where a = 1
{% endfor %}
"""
QUERY = "select a,\n       b\n  from t\n where a = 1\n"


@pytest.mark.parametrize(
    "sql",
    [
        "{% set a = 1 %} {% set b = 2 %}\n" + QUERY,
        "    {# a #} {# b #}\n" + QUERY,
        QUERY + "    {# a #} {# b #}\n",
        QUERY[:-1] + ";\n    {# a #} {# b #}\n" + QUERY,
        "select a,\n       b\n  from t\n    {% if true %} where a = 1 {% endif %}\n",
        UNION,
    ],
)
def test_split_spaces_stop_only_the_lines_beside_them(sql):
    """The columns of the query are still laid out."""
    flat = sql.replace("       b", " b")
    fixed = lint(flat, fix=True).fix_string()[0]
    assert fixed == sql
    assert lint(fixed).get_violations() == []


@pytest.mark.parametrize("value", ["{{ e() }}", "{{ v }}"])
def test_line_which_renders_to_nothing(value):
    """SQLFluff can't change the indent of this line, so there is no error for it."""
    head = "{% macro e() %}{% endmacro %}{% set v = '' %}\n"
    sql = f"select a,\n       b\n    {value}\n  from t\n"
    assert lint(head + sql).get_violations() == []
    flat = sql.replace("       b", "b").replace("  from", "from")
    assert lint(head + flat, fix=True).fix_string()[0] == head + sql


@pytest.mark.parametrize("indent", [0, 2, 4, 8, 14])
@pytest.mark.parametrize(
    "line",
    [
        "{# a #} {# b #}",
        "{# a #} {# b #} {# c #}",
        "{# a #} {# b #} -- c",
        "{% set q = 1 %} {% set r = 2 %} {% set s = 3 %}",
    ],
)
@pytest.mark.parametrize("before", ["select", "from", "where", "order"])
def test_split_spaces_between_clauses(line, indent, before):
    """With three pieces or more, SQLFluff could write ``from`` twice."""
    sql = "select\n    b\n    , c\nfrom t\nwhere a = 1\n    and b = 2\norder by a\n"
    sql = sql.replace(before, " " * indent + line + "\n" + before)
    one = lint(sql, fix=True).fix_string()[0]
    assert "".join(one.split()) == "".join(sql.split())
    assert lint(one, fix=True).fix_string()[0] == one
    assert lint(one).get_violations() == []


def test_split_spaces_keep_only_their_line():
    sql = """\
select a
  from t
  left join u
    on t.id = u.id
    {% if true %} -- only new rows
 where a > 1
   and b = 2
       {% endif %}
 group by a
"""
    fixed = lint(sql.replace("\n  from", "\nfrom"), fix=True).fix_string()[0]
    assert [line for line in fixed.splitlines() if "endif" not in line] == [
        line for line in sql.splitlines() if "endif" not in line
    ]


@pytest.mark.parametrize("indent", [0, 4, 7])
def test_set_tag_inside_a_query(indent):
    """SQLFluff can't move this line either."""
    tag = " " * indent + "{% set q = 1 %}\n"
    sql = f"select a,\n{tag}       b\n  from t\n"
    assert lint(sql.replace("       b", "b"), fix=True).fix_string()[0] == sql
    assert lint(sql).get_violations() == []


@pytest.mark.parametrize(
    "sql",
    [
        (
            "with src as (\n  select a\n    from t\n),\n{% for m in ['x', 'y'] %} \n"
            "cte_{{ m }} as (\n  select b\n    from u\n),\n  {% endfor %}\n"
            "final as (\n  select c\n    from v\n)\nselect *\n  from final\n"
        ),
        "{% for m in ['x', 'y'] %} \nselect a\nfrom {{ m }};\n    {% endfor %}\n",
        (
            "{% for m in ['x', 'y'] %} \nselect a\nfrom {{ m }}\n"
            "{% if not loop.last %}\nunion all\n{% endif %}\n    {% endfor %}\n"
        ),
    ],
)
def test_space_after_a_loop_tag(sql):
    """It joins the indent of the ``endfor``, but only before the loop repeats."""
    one = lint(sql, fix=True).fix_string()[0]
    assert one.split() == sql.split()
    assert lint(one, fix=True).fix_string()[0] == one
    assert lint(one).get_violations() == []


def test_two_files_with_the_same_text(tmp_path):
    sql = (
        "with q as\n  (\n  select\n    a\n  from t\n  {# a #} {# b #}\n  )\n"
        "select\n   a\nfrom q\n"
    )
    config = FluffConfig(overrides={"dialect": "ansi", "rules": "River_RV01"})
    linter = Linter(config=config)
    paths = [tmp_path / name for name in ("a.sql", "b.sql")]
    for path in paths:
        path.write_text(sql, encoding="utf8")
    linter.lint_paths(
        (str(tmp_path),), fix=True, apply_fixes=True, fixed_file_suffix="_new"
    )
    one, two = (tmp_path / "a_new.sql", tmp_path / "b_new.sql")
    assert one.read_text(encoding="utf8") == two.read_text(encoding="utf8") != sql
    # Also when one linter gets the same text twice.
    fixed = [linter.lint_string(sql, fix=True).fix_string()[0] for _ in range(2)]
    assert fixed[0] == fixed[1]


def test_branches_with_the_same_code():
    """Two renders of this file have the same text. It is still one file."""
    sql = """\
select a
from t
{% if 1 == 1 %}
where a = 1
{% elif 1 == 2 %}
join u on c = 1
{% elif 1 == 3 %}
join u on c = 1
{% endif %}
and b = 2
"""
    one = lint(sql, fix=True).fix_string()[0]
    assert one.endswith("\n   and b = 2\n")
    assert lint(one, fix=True).fix_string()[0] == one
    assert lint(one).get_violations() == []


def test_renders_agree_about_a_line_which_was_just_moved():
    """The second render must not think that ``select`` is still indented."""
    sql = (
        "  select distinct\n        {% if flag %} {# n #}\nc1,\n{% else %}\ne1,\n"
        "{% endif %}\nfrom t\n"
    )
    one = lint(sql, fix=True).fix_string()[0]
    assert "\n       e1,\n       {% endif %}\n  from t\n" in one
    assert lint(one, fix=True).fix_string()[0] == one


@pytest.mark.parametrize(
    "sql",
    [
        "select a\n  from t\n where a = 1\n\t{# c #} or b = 2\n",
        (
            "select\n{%if 1==1%}\n{%endif%}\n{%if 1==2%}\n{%endif%}\nwhere a=1\n"
            "\t{%if 1==1%}\nor b=z\n    {#z#} {%elif 2==1%}\n{%endif%} \n2\n"
        ),
    ],
)
def test_unsafe_line_indented_with_a_tab(sql):
    """A tab is as wide as the river, but it is not the river's spaces."""
    one = lint(sql, fix=True).fix_string()[0]
    assert one.split() == sql.split()
    for line in sql.splitlines():
        if line.startswith("\t"):
            assert f"\n{line}\n" in one
    assert lint(one, fix=True).fix_string()[0] == one


LOOP_UNION = """\
{% for src in ['web', 'app'] %}
select
    id,
    ts
from events_{{ src }}
where ts is not null
{% if 'full' == 'refresh' %}
    and ts > '2020-01-01'
{% endif %}
{% if not loop.last %}union all{% endif %}
{% endfor %}
"""
LOOP_COLUMNS = """\
select
    id,
    {% for m in ['card', 'cash'] %}
    sum(case when method = '{{ m }}' then amount end) as {{ m }}_amount,
    {% if 'counts' == 'wanted' %}
    count(case when method = '{{ m }}' then 1 end) as {{ m }}_count,
    {% endif %}
    {% endfor %}
    sum(amount) as total
from payments
group by id
"""
LOOP_EMPTY = """\
select
    id,
    {% for col in [] %}
    {{ col }}{% if not loop.last %},{% endif %}
    {% endfor %}
    amount
from payments
where id > 0
"""


# After the empty loop, a newline a few characters off lands on another one.
LOOP_EMPTY_JOIN = """\
select
  {% for i in [] %}
  a,
  {% if not loop.last %}
  b,
  {% endif %}
  {% endfor %}
  c
from t
order by path;

select
employee_id
from employees;
"""

# There the positions are 8 and 9 characters off. These lines are 8 characters
# apart and start with the same word, so each one looks like the line before.
LOOP_EMPTY_REPEAT = """\
select
  {% for i in [] %}
  a,
  {% if not loop.last %}
  b,
  {% endif %}
  {% endfor %}
  c
from t
where c=1
and b=1
and c=2
and d=3
and e=4
"""
# With more blocks after the loop, FROM went back and forth with every fix.
LOOP_EMPTY_BLOCKS = """\
select
  {% for i in [] %}
  a,
  {% if not loop.last %}
  b,
  {% endif %}
  {% endfor %}
  c
from t
{% if 1 %}
where c = 1
{% endif %}
{% if 0 %}
and d = 1
{% endif %}
order by c
"""
LOOPS = [
    LOOP_UNION,
    LOOP_COLUMNS,
    LOOP_EMPTY,
    LOOP_EMPTY_JOIN,
    LOOP_EMPTY_REPEAT,
    LOOP_EMPTY_BLOCKS,
]


@pytest.mark.parametrize("sql", LOOPS)
def test_if_inside_a_loop(sql):
    """SQLFluff's positions are wrong in a later render of such a file."""
    config = {"max_line_length": 120}
    one = lint(sql, fix=True, **config).fix_string()[0]
    assert one.split() == sql.split()
    assert lint(one, fix=True, **config).fix_string()[0] == one
    assert lint(one, **config).get_violations() == []


def test_no_stray_space_inside_an_empty_loop():
    """A line break which is 40 characters off lands on the one before ``b``."""
    loop = (
        "{% for i in [] %}\na,\n{% if i and not loop.last and i != 'some_long_name' %}\n"
        "b,\n{% endif %}\n{% endfor %}\n"
    )
    sql = f"select\n{loop}c,\nd\nfrom t\nwhere c = 1\n"
    one = lint(sql, fix=True).fix_string()[0]
    assert one == f"select\n{loop}       c,\n       d\n  from t\n where c = 1\n"
    assert lint(one).get_violations() == []


@pytest.mark.parametrize(
    "block",
    [
        "{% if 1 == 1 %}\n    c,\n{% endif %}\n",
        "{% for i in [1, 2] %}\n    c{{ i }},\n{% endfor %}\n",
    ],
)
def test_code_removed_by_another_rule(block):
    """CV11 removes ``CAST(`` from the start of a line. Both fixes must survive."""
    sql = f"SELECT\n    a::INT AS x,\n{block}    CAST(b AS INT) AS y\nFROM t\n"
    config = {"rules": "CV11,river.keywords"}
    one = lint(sql, fix=True, **config).fix_string()[0]
    assert "b::INT AS y\n" in one
    two = lint(one, fix=True, **config).fix_string()[0]
    assert two.endswith("       b::INT AS y\n  FROM t\n")
    assert lint(two, fix=True, **config).fix_string()[0] == two
    assert lint(two, **config).get_violations() == []


def test_query_after_a_tag_on_its_line():
    """The tag is part of the line's indent, so the query starts after it."""
    sql = (
        "create view v as\n {# c #}select a from t\n{% if 1 %}\nwhere a = 1\n"
        "{% else %}\nwhere a = 2\n{% endif %}\n"
    )
    one = lint(sql, fix=True).fix_string()[0]
    assert one.split() == sql.split()
    assert (
        "\n {# c #}select a from t\n         {% if 1 %}\n         where a = 1\n" in one
    )
    assert lint(one, fix=True).fix_string()[0] == one


def test_code_after_a_tag_with_no_output():
    """SQLFluff can't change the indent before ``{% set %}``: leave the line."""
    sql = "select a\n  from t\n    {% set q = 1 %}where a = 1\n"
    one = lint(sql, fix=True).fix_string()[0]
    assert one == sql
    assert lint(one).get_violations() == []


def test_fix_a_tree_after_another_file():
    """With no templated file, the lines of the file before don't count."""
    config = FluffConfig(overrides={"dialect": "postgres", "rules": "River_RV01"})
    sql = "select a,\nb\nfrom t\n"
    fresh, _ = Linter(config=config).fix(Linter(config=config).parse_string(sql).tree)
    linter = Linter(config=config)
    linter.lint_string("select 1;\nselect 2\n", fix=True)
    warm, _ = linter.fix(linter.parse_string(sql).tree)
    assert warm.raw == fresh.raw


@pytest.mark.parametrize("flags", [["1", ""], ["", "1"], ["1", "", "1"]])
def test_same_text_with_another_context(flags):
    """Another config is another file, even with the same text."""
    sql = (
        "select a\n  from t\n{% if flag %}\n where a = 1\n{% else %}\n"
        "  join u on t.a = u.a\n{% endif %}\nand b = 2\n"
    )

    def config(flag):
        config = FluffConfig(overrides={"dialect": "postgres", "rules": "River_RV01"})
        config.set_value(["templater", "jinja", "context", "flag"], flag)
        return config

    fresh = Linter(config=config(flags[-1])).lint_string(sql, fix=True)
    linter = Linter(config=config(flags[0]))
    for flag in flags[:-1]:
        linter.lint_string(sql, fix=True, config=config(flag))
    warm = linter.lint_string(sql, fix=True, config=config(flags[-1]))
    assert warm.fix_string()[0] == fresh.fix_string()[0]
