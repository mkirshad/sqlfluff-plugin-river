# Changelog

## 0.1.0 (not released yet)

First version.

- Rule `River_RV01` (`river.keywords`): `sqlfluff lint` finds lines whose keyword doesn't end at the river, and `sqlfluff fix`
  moves them. It covers `SELECT`, `INSERT`, `UPDATE` and `DELETE`, with subqueries, CTEs and set operators.
- Setting `join_position`: `river` (default) or `text`, as in sqlstyle.guide.
- Jinja and dbt: tags go in the column of the code they hold. Every branch which SQLFluff renders is laid out.
