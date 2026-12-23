# sqlfluff-plugin-river

**River layout for [SQLFluff](https://sqlfluff.com/): `sqlfluff fix` lines up your SQL keywords in one column.**

Built by [IrshadOS](https://IrshadOS.com/)

```sql
SELECT a.id,
       a.name,
       COUNT(*) AS orders
  FROM customers AS a
  LEFT JOIN orders AS o
    ON a.id = o.customer_id
   AND o.status = 'paid'
 WHERE a.country = 'PK'
 GROUP BY a.id, a.name
```

The first word of each clause ends in the same column, and the text starts one space later. The gap down the middle is
called a *river*. SQLFluff can't write this layout by itself ([sqlfluff#1532](https://github.com/sqlfluff/sqlfluff/issues/1532)).

## Install

```bash
pip install sqlfluff-plugin-river
```

It needs Python 3.10 or newer and SQLFluff 4, from version 4.6.1.

## Set up

**You must turn off `LT02` and `LT09`.** They are SQLFluff's own indentation rules and want a different layout. If one of them
stays on, every `sqlfluff fix` changes your files again and `lint` never passes. Put this in your `.sqlfluff` file:

```ini
[sqlfluff]
dialect = postgres
exclude_rules = LT02, LT09
```

If your file already has an `exclude_rules` line, add the two rules to it. If it has a `rules` line, add `river.keywords` to
that. Then run:

```bash
sqlfluff lint models/
sqlfluff fix models/
```

To change only the layout and nothing else, run `sqlfluff fix --rules river.keywords models/`.

SQLFluff's output calls the rule `River_RV01`. `sqlfluff format` doesn't use it, so run `sqlfluff fix`.

Once installed, the rule is on for every project which uses that Python environment. In a project which shouldn't use it, add
`river.keywords` to `exclude_rules`.

## Settings

```ini
[sqlfluff:rules:river.keywords]
join_position = text
```

| `join_position` | Where joins go |
|---|---|
| `river` (default) | The first word of every join ends at the river |
| `text` | Joins start to the right of the river, as in [sqlstyle.guide](https://www.sqlstyle.guide/). A plain `JOIN` still ends at the river |

With `text`:

```sql
SELECT r.last_name
  FROM riders AS r
       INNER JOIN bikes AS b
       ON r.bike_vin_num = b.vin_num
          AND b.engine_tally > 2
```

River also uses two of SQLFluff's settings: `tab_space_size`, for lines inside brackets, and `max_line_length`. If a
clause's first item fits beside its keyword, it moves up to that line. Indents are always spaces, not tabs.

Leading commas work too. Choose them with SQLFluff's own
[comma setting](https://docs.sqlfluff.com/en/stable/configuration/layout.html).

## Jinja and dbt

A tag on its own line goes in the column of the code it holds. It doesn't indent that code, because then the river would
not be straight:

```sql
select a
     , b
     {% if is_incremental() %}
     , updated_at
     {% endif %}
  from {{ ref('orders') }}
```

## What it leaves alone

- Statements other than `SELECT`, `INSERT`, `UPDATE` and `DELETE`, for example `CREATE VIEW` and `MERGE`. A query inside
  them is laid out, starting from the column where you put it.
- Statements SQLFluff can't parse.
- Line breaks, except that it moves a clause's first item up beside its keyword. If a query is on one line, it stays there.
- Lines whose indent Jinja trims away (`{%-` and `-%}`).
- Lines next to spaces which Jinja splits. An example is an indented `{% if x %}  -- note`, or an indented macro whose output
  starts with a space. SQLFluff 4.6.1 can lose or repeat code when a fix comes near such spaces, so River is careful:
  - Between two clauses, it leaves that line as it is.
  - In a list, such as the columns of a `SELECT`, it leaves the list as it is.
  - With three or more pieces on one line, such as an indented `{# a #} {# b #} {# c #}`, it leaves the whole list, query or
    file as it is. With its Rust engine (`sqlfluff[rs]`), SQLFluff 4.6.1 can't read such a file at all, with or without River.

  Put each tag and comment on its own line, or trim the macro with `{%-` and `-%}`.
- Lines inside a query which hold only `{% set %}`, `{% do %}`, or a macro or a variable that renders to nothing, and
  indented lines where code follows such a tag. SQLFluff 4.6.1 can't change the indent before them.
- dbt macro files, because SQLFluff doesn't render what is inside a macro.

## Tested

I ran `sqlfluff fix` twice on each file, with the default settings, and compared. A file is *unstable* if the second run changes it again.

| Files | Number | River alone |
|---|---|---|
| Plain SQL from SQLFluff's own tests | 895 | 0 unstable, 0 broken, only spaces and line breaks changed |
| The same kind of SQL with Jinja blocks and loops added | 4,281 | 0 unstable, 0 broken, only spaces and line breaks changed |
| Models and tests from 7 public dbt projects | 441 | 0 unstable, 0 broken, only spaces and line breaks changed |

With `join_position = text`, I tested the dbt files only. The result is the same.

With all of SQLFluff's other rules on as well, some files are unstable. Most of them are unstable without River too:

| Files | SQLFluff, `LT02` and `LT09` off | The same, with River |
|---|---|---|
| Plain SQL (895) | 5 unstable, 0 broken | 6 unstable, 0 broken |
| With Jinja blocks added (2,942) | 43 unstable, 17 broken | 55 unstable, 17 broken |
| With an `if` inside a `for` loop, or after an empty loop (1,339) | 71 unstable, 210 broken | 67 unstable, 186 broken |
| dbt projects (441) | 2 unstable, 0 broken | 6 unstable, 0 broken |

The broken files are SQLFluff 4.6.1's own: it breaks them without River too. It is worst with an `if` inside a loop,
where its rules can cut words in two. River finds these places and leaves them alone, so with River alone the same files
come out whole. In 3 more loop files, SQLFluff's rules leave text it can't read again, with or without River. To be
safe in templated files, run River on its own first (`sqlfluff fix --rules river.keywords`), then the other rules.

In templated files, a line can need a second `sqlfluff fix`. This can happen when another rule moves code in the
same run, for example when `LT03` moves an operator past a comment, or `CV11` turns a `CAST` next to a Jinja block into
`::`. River then leaves the line for the next run, because SQLFluff 4.6.1 could damage the code. Rarely, it happens
with River alone, in a query with many Jinja blocks and macros. As with any formatter, keep your files in git and read
the diff after the first run.

One more SQLFluff 4.6.1 bug: when a `--` comment holds a Jinja tag and comes straight after code, as in
`b-- old {# c #}`, `fix` can lose part of the comment, with or without River. Put a space before `--`.

## License

MIT
