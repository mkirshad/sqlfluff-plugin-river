"""River layout for SQLFluff: keywords end in one column, text starts in the next."""

from typing import Any

from sqlfluff.core.config import load_config_resource
from sqlfluff.core.plugin import hookimpl
from sqlfluff.core.rules import BaseRule, ConfigInfo


@hookimpl
def get_rules() -> list[type[BaseRule]]:
    """Get plugin rules."""
    from sqlfluff_plugin_river.rules import Rule_River_RV01

    return [Rule_River_RV01]


@hookimpl
def load_default_config() -> dict[str, Any]:
    """Load the default config of the plugin."""
    return load_config_resource(
        package="sqlfluff_plugin_river",
        file_name="plugin_default_config.cfg",
    )


@hookimpl
def get_configs_info() -> dict[str, ConfigInfo]:
    """Get the settings of the rule, and the values they allow."""
    return {
        "join_position": {
            "validation": ["river", "text"],
            "definition": (
                "Where a join starts. With ``river`` its first word ends at the "
                "river. With ``text`` it starts where the clause's text starts."
            ),
        },
    }
