"""Read-only SQL AST validator powered by DuckDB's native C++ parser."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol

import duckdb

from analyst_agent.metadata.models import ModelMetadata
from analyst_agent.metadata.registry import MetadataRegistry
from analyst_agent.sql.models import SQLValidationResult

ALLOWED_TABLE_FUNCTIONS: frozenset[str] = frozenset({"unnest", "generate_series", "range"})

FORBIDDEN_FUNCTION_PREFIXES: tuple[str, ...] = (
    "read_",
    "write_",
    "pragma_",
    "duckdb_",
    "sqlite_",
    "postgres_",
    "mysql_",
    "parquet_",
    "iceberg_",
    "delta_",
)

FORBIDDEN_FUNCTION_NAMES: frozenset[str] = frozenset(
    {
        "glob",
        "getenv",
        "current_setting",
        "current_database",
        "current_schemas",
        "txid_current",
    }
)


class SQLValidator(Protocol):
    """Protocol for validating candidate SQL queries prior to execution."""

    def validate(self, sql: str, max_rows: int = 1000) -> SQLValidationResult: ...


@dataclass(frozen=True)
class _SourceScope:
    alias: str
    kind: Literal["model", "cte", "subquery", "table_function"]
    model: ModelMetadata | None
    columns: frozenset[str] | None  # None means dynamic output (e.g. unaliased UNNEST)
    restricted_columns: frozenset[str]


class AstSQLValidator:
    """Validates read-only SELECT queries against a MetadataRegistry using DuckDB AST."""

    def __init__(self, metadata_registry: MetadataRegistry) -> None:
        self._registry = metadata_registry

    def validate(self, sql: str, max_rows: int = 1000) -> SQLValidationResult:
        """Parse SQL AST, enforce read-only/allowlist rules, and ensure a safe LIMIT."""
        if max_rows <= 0:
            return SQLValidationResult(
                is_valid=False,
                sanitized_sql=None,
                errors=(f"max_rows must be positive, got {max_rows}",),
            )

        cleaned_sql = sql.strip()
        if not cleaned_sql:
            return SQLValidationResult(
                is_valid=False,
                sanitized_sql=None,
                errors=("SQL query cannot be empty.",),
            )

        ast_doc = _serialize_sql_ast(cleaned_sql)
        if ast_doc.get("error"):
            err_msg = str(ast_doc.get("error_message") or "Invalid SQL")
            if "Only SELECT statements can be serialized" in err_msg:
                return SQLValidationResult(
                    is_valid=False,
                    sanitized_sql=None,
                    errors=(
                        "Only read-only SELECT queries are permitted; "
                        "DDL, DML, COPY, ATTACH, PRAGMA, and system commands are forbidden.",
                    ),
                )
            return SQLValidationResult(
                is_valid=False,
                sanitized_sql=None,
                errors=(f"SQL syntax error: {err_msg}",),
            )

        statements = ast_doc.get("statements")
        if not isinstance(statements, list) or len(statements) != 1:
            return SQLValidationResult(
                is_valid=False,
                sanitized_sql=None,
                errors=("Multiple SQL statements are forbidden; submit a single SELECT query.",),
            )

        root_stmt = statements[0]
        if not isinstance(root_stmt, Mapping) or not isinstance(root_stmt.get("node"), Mapping):
            return SQLValidationResult(
                is_valid=False,
                sanitized_sql=None,
                errors=("Malformed SQL statement AST.",),
            )

        root_node: Mapping[str, Any] = root_stmt["node"]
        errors: list[str] = []
        ref_models: list[str] = []
        ref_columns: list[str] = []

        _check_forbidden_functions(root_node, errors)

        self._validate_query_node(
            node=root_node,
            active_ctes={},
            outer_sources={},
            errors=errors,
            ref_models=ref_models,
            ref_columns=ref_columns,
        )

        has_top_limit = _inspect_top_level_limit(root_node, max_rows=max_rows, errors=errors)

        if errors:
            return SQLValidationResult(
                is_valid=False,
                sanitized_sql=None,
                referenced_models=tuple(ref_models),
                referenced_columns=tuple(ref_columns),
                errors=tuple(_dedupe(errors)),
            )

        base_sql = _strip_trailing_semicolons(cleaned_sql)
        if has_top_limit:
            sanitized = base_sql
        else:
            sanitized = f"{base_sql}\nLIMIT {max_rows}"
            recheck_doc = _serialize_sql_ast(sanitized)
            if recheck_doc.get("error"):
                return SQLValidationResult(
                    is_valid=False,
                    sanitized_sql=None,
                    errors=(
                        "Failed to apply mandatory row LIMIT safely "
                        "(check for unclosed trailing comments).",
                    ),
                )
            recheck_stmts = recheck_doc.get("statements") or []
            recheck_node = recheck_stmts[0].get("node", {}) if recheck_stmts else {}
            recheck_errors: list[str] = []
            if not _inspect_top_level_limit(recheck_node, max_rows=max_rows, errors=recheck_errors):
                return SQLValidationResult(
                    is_valid=False,
                    sanitized_sql=None,
                    errors=("Mandatory LIMIT injection was swallowed by trailing SQL syntax.",),
                )

        return SQLValidationResult(
            is_valid=True,
            sanitized_sql=sanitized,
            referenced_models=tuple(ref_models),
            referenced_columns=tuple(ref_columns),
            errors=(),
        )

    def _validate_query_node(
        self,
        node: Mapping[str, Any],
        active_ctes: dict[str, frozenset[str] | None],
        outer_sources: Mapping[str, _SourceScope],
        errors: list[str],
        ref_models: list[str],
        ref_columns: list[str],
    ) -> frozenset[str] | None:
        """Validate a SELECT_NODE or SET_OPERATION_NODE and return its output column names."""
        local_ctes = dict(active_ctes)
        cte_entries = node.get("cte_map", {}).get("map", [])
        if isinstance(cte_entries, list):
            for entry in cte_entries:
                if not isinstance(entry, Mapping):
                    continue
                cte_key = str(entry.get("key") or "").strip().lower()
                val = entry.get("value")
                if not cte_key or not isinstance(val, Mapping):
                    continue
                cte_aliases = [
                    str(a).strip().lower() for a in (val.get("aliases") or []) if str(a).strip()
                ]
                sub_query = val.get("query")
                sub_node = sub_query.get("node") if isinstance(sub_query, Mapping) else None
                if isinstance(sub_node, Mapping):
                    inferred_cols = self._validate_query_node(
                        node=sub_node,
                        active_ctes=local_ctes,
                        outer_sources=outer_sources,
                        errors=errors,
                        ref_models=ref_models,
                        ref_columns=ref_columns,
                    )
                    local_ctes[cte_key] = frozenset(cte_aliases) if cte_aliases else inferred_cols

        node_type = str(node.get("type") or "")
        if node_type == "SET_OPERATION_NODE":
            left_node = node.get("left")
            right_node = node.get("right")
            left_cols: frozenset[str] | None = None
            if isinstance(left_node, Mapping):
                left_cols = self._validate_query_node(
                    node=left_node,
                    active_ctes=local_ctes,
                    outer_sources=outer_sources,
                    errors=errors,
                    ref_models=ref_models,
                    ref_columns=ref_columns,
                )
            if isinstance(right_node, Mapping):
                self._validate_query_node(
                    node=right_node,
                    active_ctes=local_ctes,
                    outer_sources=outer_sources,
                    errors=errors,
                    ref_models=ref_models,
                    ref_columns=ref_columns,
                )
            return left_cols

        if node_type != "SELECT_NODE":
            errors.append(f"Unsupported SQL query node type: {node_type!r}")
            return None

        local_sources: dict[str, _SourceScope] = {}
        from_table = node.get("from_table")
        if isinstance(from_table, Mapping):
            self._collect_from_sources(
                table_node=from_table,
                active_ctes=local_ctes,
                outer_sources=outer_sources,
                local_sources=local_sources,
                errors=errors,
                ref_models=ref_models,
                ref_columns=ref_columns,
            )

        select_list = node.get("select_list") or []
        output_cols, select_aliases = self._inspect_select_list_outputs_and_stars(
            select_list=select_list,
            local_sources=local_sources,
            errors=errors,
            ref_columns=ref_columns,
        )

        combined_outer = {**outer_sources, **local_sources}

        for expr in select_list:
            if isinstance(expr, Mapping):
                self._validate_expression(
                    expr=expr,
                    local_sources=local_sources,
                    outer_sources=outer_sources,
                    active_ctes=local_ctes,
                    select_aliases=select_aliases,
                    allow_select_aliases=True,
                    errors=errors,
                    ref_models=ref_models,
                    ref_columns=ref_columns,
                )

        where_clause = node.get("where_clause")
        if isinstance(where_clause, Mapping):
            self._validate_expression(
                expr=where_clause,
                local_sources=local_sources,
                outer_sources=outer_sources,
                active_ctes=local_ctes,
                select_aliases=select_aliases,
                allow_select_aliases=False,
                errors=errors,
                ref_models=ref_models,
                ref_columns=ref_columns,
            )

        for grp_expr in node.get("group_expressions") or []:
            if isinstance(grp_expr, Mapping):
                self._validate_expression(
                    expr=grp_expr,
                    local_sources=local_sources,
                    outer_sources=outer_sources,
                    active_ctes=local_ctes,
                    select_aliases=select_aliases,
                    allow_select_aliases=True,
                    errors=errors,
                    ref_models=ref_models,
                    ref_columns=ref_columns,
                )

        for post_key in ("having", "qualify"):
            post_expr = node.get(post_key)
            if isinstance(post_expr, Mapping):
                self._validate_expression(
                    expr=post_expr,
                    local_sources=local_sources,
                    outer_sources=outer_sources,
                    active_ctes=local_ctes,
                    select_aliases=select_aliases,
                    allow_select_aliases=True,
                    errors=errors,
                    ref_models=ref_models,
                    ref_columns=ref_columns,
                )

        for mod in node.get("modifiers") or []:
            if isinstance(mod, Mapping) and mod.get("type") == "ORDER_MODIFIER":
                for order_item in mod.get("orders") or []:
                    if isinstance(order_item, Mapping) and isinstance(
                        order_item.get("expression"), Mapping
                    ):
                        self._validate_expression(
                            expr=order_item["expression"],
                            local_sources=local_sources,
                            outer_sources=combined_outer,
                            active_ctes=local_ctes,
                            select_aliases=select_aliases,
                            allow_select_aliases=True,
                            errors=errors,
                            ref_models=ref_models,
                            ref_columns=ref_columns,
                        )

        return output_cols

    def _collect_from_sources(
        self,
        table_node: Mapping[str, Any],
        active_ctes: dict[str, frozenset[str] | None],
        outer_sources: Mapping[str, _SourceScope],
        local_sources: dict[str, _SourceScope],
        errors: list[str],
        ref_models: list[str],
        ref_columns: list[str],
    ) -> list[_SourceScope]:
        t_type = str(table_node.get("type") or "")
        if t_type == "EMPTY":
            return []

        if t_type == "BASE_TABLE":
            schema_name = str(table_node.get("schema_name") or "").strip()
            catalog_name = str(table_node.get("catalog_name") or "").strip()
            table_name = str(table_node.get("table_name") or "").strip()
            raw_alias = str(table_node.get("alias") or "").strip()
            effective_alias = (raw_alias or table_name).lower()

            if schema_name or catalog_name:
                qualified = ".".join(p for p in (catalog_name, schema_name, table_name) if p)
                errors.append(
                    f"Schema- or catalog-qualified table reference {qualified!r} is forbidden."
                )
                return []

            t_key = table_name.lower()
            if t_key in active_ctes:
                scope = _SourceScope(
                    alias=effective_alias,
                    kind="cte",
                    model=None,
                    columns=active_ctes[t_key],
                    restricted_columns=frozenset(),
                )
                local_sources[effective_alias] = scope
                return [scope]

            model = self._registry.get_model(table_name)
            if model is None:
                errors.append(f"Table {table_name!r} is not a registered Gold Layer model.")
                return []

            if model.name not in ref_models:
                ref_models.append(model.name)

            allowed_cols = frozenset(model.columns.keys())
            restricted_cols = frozenset(k for k, col in model.columns.items() if col.restricted)
            scope = _SourceScope(
                alias=effective_alias,
                kind="model",
                model=model,
                columns=allowed_cols,
                restricted_columns=restricted_cols,
            )
            local_sources[effective_alias] = scope
            return [scope]

        if t_type == "JOIN":
            left_scopes: list[_SourceScope] = []
            right_scopes: list[_SourceScope] = []
            left_node = table_node.get("left")
            right_node = table_node.get("right")
            if isinstance(left_node, Mapping):
                left_scopes = self._collect_from_sources(
                    table_node=left_node,
                    active_ctes=active_ctes,
                    outer_sources=outer_sources,
                    local_sources=local_sources,
                    errors=errors,
                    ref_models=ref_models,
                    ref_columns=ref_columns,
                )
            if isinstance(right_node, Mapping):
                right_scopes = self._collect_from_sources(
                    table_node=right_node,
                    active_ctes=active_ctes,
                    outer_sources=outer_sources,
                    local_sources=local_sources,
                    errors=errors,
                    ref_models=ref_models,
                    ref_columns=ref_columns,
                )

            condition = table_node.get("condition")
            if isinstance(condition, Mapping):
                self._validate_expression(
                    expr=condition,
                    local_sources=local_sources,
                    outer_sources=outer_sources,
                    active_ctes=active_ctes,
                    select_aliases=frozenset(),
                    allow_select_aliases=False,
                    errors=errors,
                    ref_models=ref_models,
                    ref_columns=ref_columns,
                )

            for using_col in table_node.get("using_columns") or []:
                col_str = str(using_col).strip()
                col_key = col_str.lower()
                for side_label, side_scopes in (
                    ("left", left_scopes),
                    ("right", right_scopes),
                ):
                    if side_scopes and not _check_using_column_in_scopes(
                        col_key=col_key,
                        col_raw=col_str,
                        scopes=side_scopes,
                        errors=errors,
                        ref_columns=ref_columns,
                    ):
                        errors.append(
                            f"JOIN USING column {col_str!r} is not valid on {side_label} side."
                        )

            return [*left_scopes, *right_scopes]

        if t_type == "SUBQUERY":
            raw_alias = str(table_node.get("alias") or "").strip().lower()
            col_aliases = [
                str(a).strip().lower()
                for a in (table_node.get("column_name_alias") or [])
                if str(a).strip()
            ]
            sub_obj = table_node.get("subquery")
            sub_node = sub_obj.get("node") if isinstance(sub_obj, Mapping) else None
            sub_cols: frozenset[str] | None = None
            if isinstance(sub_node, Mapping):
                sub_cols = self._validate_query_node(
                    node=sub_node,
                    active_ctes=active_ctes,
                    outer_sources={**outer_sources, **local_sources},
                    errors=errors,
                    ref_models=ref_models,
                    ref_columns=ref_columns,
                )
            effective_cols = frozenset(col_aliases) if col_aliases else sub_cols
            scope = _SourceScope(
                alias=raw_alias or "_subquery",
                kind="subquery",
                model=None,
                columns=effective_cols,
                restricted_columns=frozenset(),
            )
            if raw_alias:
                local_sources[raw_alias] = scope
            return [scope]

        if t_type == "TABLE_FUNCTION":
            func_obj = table_node.get("function")
            func_name = (
                str(func_obj.get("function_name") or "").strip().lower()
                if isinstance(func_obj, Mapping)
                else ""
            )
            if func_name not in ALLOWED_TABLE_FUNCTIONS:
                errors.append(
                    f"Table function {func_name or '<unknown>'!r} is forbidden; "
                    "query registered Gold Layer models directly."
                )
                return []

            if isinstance(func_obj, Mapping):
                for arg_expr in func_obj.get("children") or []:
                    if isinstance(arg_expr, Mapping):
                        self._validate_expression(
                            expr=arg_expr,
                            local_sources=local_sources,
                            outer_sources=outer_sources,
                            active_ctes=active_ctes,
                            select_aliases=frozenset(),
                            allow_select_aliases=False,
                            errors=errors,
                            ref_models=ref_models,
                            ref_columns=ref_columns,
                        )

            raw_alias = str(table_node.get("alias") or func_name).strip().lower()
            col_aliases = [
                str(a).strip().lower()
                for a in (table_node.get("column_name_alias") or [])
                if str(a).strip()
            ]
            scope = _SourceScope(
                alias=raw_alias,
                kind="table_function",
                model=None,
                columns=frozenset(col_aliases) if col_aliases else None,
                restricted_columns=frozenset(),
            )
            local_sources[raw_alias] = scope
            return [scope]

        errors.append(f"Unsupported FROM clause table construct: {t_type!r}")
        return []

    def _inspect_select_list_outputs_and_stars(
        self,
        select_list: Sequence[Any],
        local_sources: Mapping[str, _SourceScope],
        errors: list[str],
        ref_columns: list[str],
    ) -> tuple[frozenset[str] | None, frozenset[str]]:
        out_cols: set[str] = set()
        aliases: set[str] = set()
        has_dynamic_star = False

        for item in select_list:
            if not isinstance(item, Mapping):
                continue

            alias = str(item.get("alias") or "").strip().lower()
            if alias:
                aliases.add(alias)
                out_cols.add(alias)

            if item.get("type") == "STAR" or item.get("class") == "STAR":
                rel_name = str(item.get("relation_name") or "").strip().lower()
                if rel_name:
                    target = local_sources.get(rel_name)
                    if target is None:
                        errors.append(f"Unknown table or alias {rel_name!r} in '{rel_name}.*'.")
                        continue
                    targets = [target]
                else:
                    targets = list(local_sources.values())

                for src in targets:
                    if src.kind == "model" and src.model is not None:
                        if src.restricted_columns:
                            restricted_list = sorted(src.restricted_columns)
                            errors.append(
                                f"Wildcard SELECT * on model {src.model.name!r} is "
                                f"forbidden because it contains restricted column(s): "
                                f"{restricted_list}."
                            )
                        for col_meta in src.model.list_columns(include_restricted=False):
                            out_cols.add(col_meta.physical_name.lower())
                            _record_col(ref_columns, f"{src.model.name}.{col_meta.physical_name}")
                    elif src.columns is not None:
                        out_cols.update(src.columns)
                    else:
                        has_dynamic_star = True
                continue

            if not alias and item.get("type") == "COLUMN_REF":
                names = item.get("column_names") or []
                if isinstance(names, list) and names:
                    out_cols.add(str(names[-1]).strip().lower())

        return (None if has_dynamic_star else frozenset(out_cols)), frozenset(aliases)

    def _validate_expression(
        self,
        expr: Mapping[str, Any],
        local_sources: Mapping[str, _SourceScope],
        outer_sources: Mapping[str, _SourceScope],
        active_ctes: dict[str, frozenset[str] | None],
        select_aliases: frozenset[str],
        allow_select_aliases: bool,
        errors: list[str],
        ref_models: list[str],
        ref_columns: list[str],
    ) -> None:
        expr_class = str(expr.get("class") or "")
        expr_type = str(expr.get("type") or "")

        if expr_class == "STAR" or expr_type == "STAR":
            return

        if expr_class == "COLUMN_REF" or expr_type == "COLUMN_REF":
            raw_names = [str(n).strip() for n in (expr.get("column_names") or []) if str(n).strip()]
            self._validate_column_ref(
                raw_names=raw_names,
                local_sources=local_sources,
                outer_sources=outer_sources,
                select_aliases=select_aliases if allow_select_aliases else frozenset(),
                errors=errors,
                ref_columns=ref_columns,
            )
            return

        if expr_class == "SUBQUERY" or expr_type == "SUBQUERY":
            child_expr = expr.get("child")
            if isinstance(child_expr, Mapping):
                self._validate_expression(
                    expr=child_expr,
                    local_sources=local_sources,
                    outer_sources=outer_sources,
                    active_ctes=active_ctes,
                    select_aliases=select_aliases,
                    allow_select_aliases=allow_select_aliases,
                    errors=errors,
                    ref_models=ref_models,
                    ref_columns=ref_columns,
                )
            sub_obj = expr.get("subquery")
            sub_node = sub_obj.get("node") if isinstance(sub_obj, Mapping) else None
            if isinstance(sub_node, Mapping):
                self._validate_query_node(
                    node=sub_node,
                    active_ctes=active_ctes,
                    outer_sources={**outer_sources, **local_sources},
                    errors=errors,
                    ref_models=ref_models,
                    ref_columns=ref_columns,
                )
            return

        for key, value in expr.items():
            if key == "subquery":
                continue
            if isinstance(value, Mapping):
                self._validate_expression(
                    expr=value,
                    local_sources=local_sources,
                    outer_sources=outer_sources,
                    active_ctes=active_ctes,
                    select_aliases=select_aliases,
                    allow_select_aliases=allow_select_aliases,
                    errors=errors,
                    ref_models=ref_models,
                    ref_columns=ref_columns,
                )
            elif isinstance(value, list):
                for elem in value:
                    if isinstance(elem, Mapping):
                        self._validate_expression(
                            expr=elem,
                            local_sources=local_sources,
                            outer_sources=outer_sources,
                            active_ctes=active_ctes,
                            select_aliases=select_aliases,
                            allow_select_aliases=allow_select_aliases,
                            errors=errors,
                            ref_models=ref_models,
                            ref_columns=ref_columns,
                        )

    def _validate_column_ref(
        self,
        raw_names: list[str],
        local_sources: Mapping[str, _SourceScope],
        outer_sources: Mapping[str, _SourceScope],
        select_aliases: frozenset[str],
        errors: list[str],
        ref_columns: list[str],
    ) -> None:
        if not raw_names:
            return

        if len(raw_names) >= 3:
            joined = ".".join(raw_names)
            errors.append(f"Schema-qualified column reference {joined!r} is forbidden.")
            return

        if len(raw_names) == 2:
            qual_raw, col_raw = raw_names[0], raw_names[1]
            qual_key = qual_raw.lower()
            col_key = col_raw.lower()
            src = local_sources.get(qual_key) or outer_sources.get(qual_key)
            if src is None:
                errors.append(
                    f"Unknown table or alias {qual_raw!r} in column '{qual_raw}.{col_raw}'."
                )
                return
            _check_column_on_source(
                src=src,
                col_key=col_key,
                col_raw=col_raw,
                errors=errors,
                ref_columns=ref_columns,
            )
            return

        col_raw = raw_names[0]
        col_key = col_raw.lower()

        for scopes in (local_sources.values(), outer_sources.values()):
            matched_any = False
            for src in scopes:
                if src.kind == "model" and src.model is not None:
                    if col_key in src.restricted_columns:
                        errors.append(
                            f"Access to restricted column "
                            f"'{src.model.name}.{col_raw}' is forbidden."
                        )
                        return
                    if src.columns is not None and col_key in src.columns:
                        matched_any = True
                        phys = src.model.columns[col_key].physical_name
                        _record_col(ref_columns, f"{src.model.name}.{phys}")
                elif src.columns is None or col_key in src.columns:
                    matched_any = True
            if matched_any:
                return

        if col_key in select_aliases:
            return

        errors.append(f"Unknown or undocumented column {col_raw!r}.")


def _check_column_on_source(
    src: _SourceScope,
    col_key: str,
    col_raw: str,
    errors: list[str],
    ref_columns: list[str],
) -> None:
    if src.kind == "model" and src.model is not None:
        if col_key in src.restricted_columns:
            errors.append(f"Access to restricted column '{src.model.name}.{col_raw}' is forbidden.")
            return
        if src.columns is None or col_key not in src.columns:
            errors.append(
                f"Unknown or undocumented column {col_raw!r} on model {src.model.name!r}."
            )
            return
        phys = src.model.columns[col_key].physical_name
        _record_col(ref_columns, f"{src.model.name}.{phys}")
        return

    if src.columns is not None and col_key not in src.columns:
        errors.append(f"Column {col_raw!r} does not exist on CTE/subquery {src.alias!r}.")


def _check_using_column_in_scopes(
    col_key: str,
    col_raw: str,
    scopes: Sequence[_SourceScope],
    errors: list[str],
    ref_columns: list[str],
) -> bool:
    found = False
    for src in scopes:
        if src.kind == "model" and src.model is not None:
            if col_key in src.restricted_columns:
                errors.append(
                    f"Access to restricted column '{src.model.name}.{col_raw}' is forbidden."
                )
                return True
            if src.columns is not None and col_key in src.columns:
                found = True
                phys = src.model.columns[col_key].physical_name
                _record_col(ref_columns, f"{src.model.name}.{phys}")
        elif src.columns is None or col_key in src.columns:
            found = True
    return found


def _check_forbidden_functions(node: Any, errors: list[str]) -> None:
    if isinstance(node, Mapping):
        if node.get("class") == "FUNCTION" or node.get("type") == "FUNCTION":
            fn_name = str(node.get("function_name") or "").strip().lower()
            if fn_name in FORBIDDEN_FUNCTION_NAMES or fn_name.startswith(
                FORBIDDEN_FUNCTION_PREFIXES
            ):
                errors.append(f"Function {fn_name!r} is forbidden for security reasons.")
        for val in node.values():
            _check_forbidden_functions(val, errors)
    elif isinstance(node, list):
        for item in node:
            _check_forbidden_functions(item, errors)


def _inspect_top_level_limit(
    root_node: Mapping[str, Any], max_rows: int, errors: list[str]
) -> bool:
    modifiers = root_node.get("modifiers") or []
    for mod in modifiers:
        if isinstance(mod, Mapping) and mod.get("type") == "LIMIT_MODIFIER":
            limit_expr = mod.get("limit")
            if not isinstance(limit_expr, Mapping) or (limit_expr.get("type") != "VALUE_CONSTANT"):
                errors.append("Query LIMIT must specify a constant integer within max_rows.")
                return True

            val_box = limit_expr.get("value")
            raw_val = val_box.get("value") if isinstance(val_box, Mapping) else None
            if not isinstance(raw_val, int):
                errors.append("Query LIMIT must be an integer literal.")
                return True
            if raw_val < 0 or raw_val > max_rows:
                errors.append(f"Query LIMIT {raw_val} exceeds maximum allowed max_rows={max_rows}.")
            return True
    return False


def _serialize_sql_ast(sql: str) -> dict[str, Any]:
    con = duckdb.connect(":memory:")
    try:
        row = con.execute("SELECT json_serialize_sql(?)", [sql]).fetchone()
        if row is None or not isinstance(row[0], str):
            return {"error": True, "error_message": "Failed to serialize SQL AST"}
        parsed = json.loads(row[0])
        return parsed if isinstance(parsed, dict) else {"error": True}
    finally:
        con.close()


def _strip_trailing_semicolons(sql: str) -> str:
    result = sql.strip()
    while result.endswith(";"):
        result = result[:-1].rstrip()
    return result


def _record_col(ref_columns: list[str], canonical: str) -> None:
    if canonical not in ref_columns:
        ref_columns.append(canonical)


def _dedupe(items: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out
