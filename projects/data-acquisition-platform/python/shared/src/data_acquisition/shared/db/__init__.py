from importlib.resources import files

SCHEMA_VERSION = 8


def schema_sql() -> str:
    return files(__package__).joinpath("schema.sql").read_text(encoding="utf-8")


def legacy_schema_sql() -> str:
    return files(__package__).joinpath("legacy_schema.sql").read_text(encoding="utf-8")
