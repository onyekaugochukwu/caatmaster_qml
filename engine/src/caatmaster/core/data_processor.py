"""
Data Processor for CAATmaster
Handles data import, export, and transformations using Polars
"""
import polars as pl
from typing import Dict, Any, List, Optional, Tuple
from pathlib import Path
import re
import hashlib
import time
from datetime import datetime
import numpy as np
import inspect

# Import the operation registry
from .operation_registry import OPERATION_REGISTRY, TransformationStepType

_BARE_COL_PATTERN = re.compile(r'(?<!\.)\bcol\(')


def _resolve_col_shorthand(expr: str) -> str:
    """Rewrite the user-facing col('Name') shorthand to the pl.col('Name')
    Polars actually needs in scope for eval() - every dialog that accepts
    a raw expression (Custom Column from Math, Calculated Columns, Query
    Sheet) advertises the short form in its placeholder text, so all three
    must accept it identically rather than only the one that happens to
    perform this substitution itself."""
    return _BARE_COL_PATTERN.sub('pl.col(', expr)


class StepInputError(ValueError):
    """A step can't run on this data: a column it uses is missing, a setting
    is out of range, or a {{parameter}} it refers to isn't defined. Raised
    before the step runs, so a test never silently does nothing."""


# Operations whose "mapping" setting maps a role ("payment", "exposure",
# ...) to a column of the dataset; every mapped column must exist.
ROLE_MAPPING_OPERATIONS = {
    "ifrs9_staging", "ifrs9_scenario_ecl", "ifrs9_provision_matrix", "ifrs16_lease_liability",
    "ias2_nrv_writedown", "ias21_fx_rate_check", "ias37_provision_trend", "ias12_dta_recoverability",
    "financial_ratios", "altman_z_score", "sox_control_evaluation", "isa505_confirmations",
}
_PARAM_REF = re.compile(r"^\s*\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}\s*$")


def validate_step_inputs(df: pl.DataFrame, operation_id: str, params: Dict[str, Any]) -> Dict[str, Any]:
    """Check a step against the data it is about to run on, and resolve
    {{parameter}} references in numeric settings. Returns the params to
    use. Raises StepInputError naming the step and what is wrong."""
    op = OPERATION_REGISTRY.get(operation_id) or {}
    label = op.get("display_name", operation_id)
    schema = op.get("parameter_schema", {}) or {}
    project_params = params.get("_pipeline_parameters") or {}
    out = dict(params)
    problems: List[str] = []
    missing: List[Tuple[str, str]] = []

    def need(col: Any, what: str):
        if isinstance(col, str) and col and col not in df.columns:
            missing.append((what, col))

    for key, spec in schema.items():
        v = out.get(key)
        t = spec.get("type")
        what = spec.get("label", key)
        # {{name}} in a numeric setting reads the project parameter.
        if t in ("number", "float", "int", "integer") and isinstance(v, str):
            m = _PARAM_REF.match(v)
            if m:
                name = m.group(1)
                if name not in project_params:
                    problems.append(f"{what} refers to {{{{{name}}}}}, which isn't a project parameter")
                    continue
                v = project_params[name]
            try:
                v = int(v) if t in ("int", "integer") else float(v)
            except (TypeError, ValueError):
                problems.append(f"{what} must be a number, got '{v}'")
                continue
            out[key] = v
        if v is None or v == "" or v == [] or v == {}:
            continue
        if t == "column":
            need(v, what)
        elif t == "list[column]" and isinstance(v, (list, tuple)):
            for c in v:
                need(c, what)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            lo, hi = spec.get("min"), spec.get("max")
            if lo is not None and v < lo or hi is not None and v > hi:
                rng = f"between {lo} and {hi}" if lo is not None and hi is not None else (f"at least {lo}" if lo is not None else f"at most {hi}")
                hint = f" ({spec['range_hint']})" if spec.get("range_hint") else ""
                problems.append(f"{what} must be {rng}, got {v}{hint}")
    # {{name}} inside grouped settings (thresholds, weights, rule limits):
    # resolved the same way, never passed on as text.
    def resolve(v, where):
        if isinstance(v, str):
            m = _PARAM_REF.match(v)
            if m:
                if m.group(1) not in project_params:
                    problems.append(f"{where} refers to {{{{{m.group(1)}}}}}, which isn't a project parameter")
                    return v
                return project_params[m.group(1)]
            return v
        if isinstance(v, dict):
            return {k: resolve(x, f"{where}: {k}") for k, x in v.items()}
        if isinstance(v, list):
            return [resolve(x, where) for x in v]
        return v
    for key, spec in schema.items():
        if spec.get("type") in ("dict", "list[dict]") and key != "mapping" and out.get(key) not in (None, "", {}, []):
            out[key] = resolve(out[key], spec.get("label", key))
    if operation_id in ROLE_MAPPING_OPERATIONS and isinstance(out.get("mapping"), dict):
        for role, col in out["mapping"].items():
            need(col, f"mapping for '{role}'")
    if missing:
        cols = "; ".join(f"{what}: column '{col}' isn't in the data" for what, col in missing)
        problems.insert(0, cols + f". Columns available: {', '.join(df.columns[:25])}" + ("…" if df.width > 25 else ""))
    if problems:
        raise StepInputError(f"{label} can't run: " + "; ".join(problems))
    return out


def plain_metrics(value: Any) -> Any:
    """Numpy scalars in step metrics become plain Python values, so
    run.json, the .caat file and reports serialise them as they read."""
    if isinstance(value, dict):
        return {k: plain_metrics(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(plain_metrics(v) for v in value)
    if type(value).__module__ == "numpy" and hasattr(value, "item"):
        try:
            return value.item()
        except (ValueError, TypeError):
            return value
    return value


def blank_expr(col: "pl.Expr") -> "pl.Expr":
    """True where a value is missing: null, empty text, or only spaces. A
    test for "no description" or "no approver" must catch all three; an
    empty string is just as missing as a null."""
    return col.is_null() | (col.cast(pl.Utf8, strict=False).str.strip_chars() == "").fill_null(True)


class DataProcessor:
    """
    A stateless processor that executes individual data transformation operations.
    The methods in this class are called by the TransformationPipeline.
    """

    def _format_column_template(self, template: str, params: Dict[str, Any]) -> str:
        """Format a column name template with parameters.

        Missing placeholders are replaced with the placeholder name (without braces).
        """
        # Find all placeholders
        placeholders = set(re.findall(r'\{([^}]+)\}', template))
        # Build mapping
        mapping = {}
        for ph in placeholders:
            if ph in params and params[ph] is not None:
                mapping[ph] = str(params[ph])
            else:
                # Fallback to placeholder name
                mapping[ph] = ph
        # Replace placeholders
        result = template
        for ph, val in mapping.items():
            result = result.replace('{' + ph + '}', val)
        return result

    def _map_parameters_to_method(self, method, params: Dict[str, Any]) -> Dict[str, Any]:
        """Map parameter names to match method signature.

        Handles common aliases like 'output_column' -> 'output_col'.
        Removes parameters not accepted by the method.
        """
        import inspect
        sig = inspect.signature(method)
        param_names = set(sig.parameters.keys())
        # Remove 'self' and 'df' as they are provided separately
        param_names.discard('self')
        param_names.discard('df')

        # Common alias mapping (schema param -> method param)
        alias_map = {
            'output_column': 'output_col',
            'probability_column': 'probability_col',
            'confidence_column': 'confidence_col',
            'deviation_column': 'deviation_col',
            'score_column': 'score_col',
            'flag_column': 'flag_col',
            'missing_count_column': 'missing_count_col',
            'var_name': 'var_name',
            'value_name': 'value_name',
        }

        mapped_params = {}
        for key, value in params.items():
            # The method's own name for a setting wins; the alias is only
            # for methods that use the short form (output_col). Taking the
            # alias first silently dropped settings like output_column.
            if key in param_names:
                mapped_key = key
            else:
                mapped_key = alias_map.get(key, key)
            if mapped_key in param_names and mapped_key not in mapped_params:
                mapped_params[mapped_key] = value
            # If key not in param_names, drop it (e.g., 'operation')

        return mapped_params

    def _call_mapped_method(self, method, df: pl.DataFrame, params: Dict[str, Any], **extra_kwargs):
        """Call a method with mapped parameters and extra keyword arguments."""
        mapped = self._map_parameters_to_method(method, params)
        mapped.update(extra_kwargs)
        return method(df, **mapped)

    def apply_operation(self, df: pl.DataFrame, operation_id: str, params: Dict[str, Any]) -> pl.DataFrame:
        """
        Main dispatcher for all transformation operations.

        Args:
            df: The input Polars DataFrame.
            operation_id: The unique ID of the operation from OPERATION_REGISTRY.
            params: A dictionary of parameters for the operation.

        Returns:
            A new Polars DataFrame with the operation applied.
        """
        # Look up the operation to find its type
        op_info = OPERATION_REGISTRY.get(operation_id)
        if not op_info:
            raise ValueError(f"Unknown operation_id: {operation_id}")

        op_type = op_info['type']

        # Fail loudly before running: every column this step uses must be
        # in the data, and every setting in range (see validate_step_inputs).
        params = validate_step_inputs(df, operation_id, params)

        # Generate output column name(s) from the source column
        column = params.get('column')
        creates_columns = op_info.get('creates_columns', False)
        if creates_columns and column:
            if isinstance(creates_columns, list):
                # Multiple columns created (e.g., split operations)
                # Only generate if output_cols not already provided
                if 'output_cols' not in params:
                    format_params = params.copy()
                    output_cols = [self._format_column_template(col_name, format_params) for col_name in creates_columns]
                    # If only one column, use output_col (singular) instead of output_cols (plural)
                    if len(output_cols) == 1:
                        # Only set output_col if not already provided
                        if 'output_col' not in params:
                            params['output_col'] = output_cols[0]
                    else:
                        params['output_cols'] = output_cols
            elif creates_columns is True:
                # Single column created
                # Only generate output_col if not already provided
                if 'output_col' not in params:
                    naming_pattern = op_info.get('column_naming_pattern', '{column}_{operation}')
                    format_params = params.copy()
                    format_params['operation'] = operation_id.split('_')[-1]
                    output_col = self._format_column_template(naming_pattern, format_params)
                    params['output_col'] = output_col

        # Dispatch based on operation type or specific ID
        # SQL (DuckDB)
        if operation_id == 'sql_query':
            return self.sql_query(
                df, params.get('query', ''), params.get('table_name', 'df'),
                params.get('_pipeline_parameters')
            )
        # Text transformations
        elif operation_id == 'text_uppercase':
            return self._call_mapped_method(self.uppercase, df, params)
        elif operation_id == 'text_lowercase':
            return self._call_mapped_method(self.lowercase, df, params)
        elif operation_id == 'text_titlecase':
            return self._call_mapped_method(self.titlecase, df, params)
        elif operation_id == 'text_trim':
            return self._call_mapped_method(self.trim, df, params)
        elif operation_id == 'text_extract_numbers':
            return self._call_mapped_method(self.extract_numbers, df, params)
        elif operation_id == 'text_extract_text':
            return self._call_mapped_method(self.extract_text, df, params)
        elif operation_id == 'text_reverse':
            return self._call_mapped_method(self.reverse_text, df, params)
        elif operation_id == 'text_length':
            return self._call_mapped_method(self.text_length, df, params)
        elif operation_id == 'text_hash_md5':
            return self._call_mapped_method(self.hash_md5, df, params)
        elif operation_id == 'text_soundex':
            return self._call_mapped_method(self.soundex, df, params)

        # Text extraction operations (LEFT/RIGHT/MID style)
        elif operation_id == 'text_extract_first':
            return self._call_mapped_method(self.extract_first_chars, df, params)
        elif operation_id == 'text_extract_last':
            return self._call_mapped_method(self.extract_last_chars, df, params)
        elif operation_id == 'text_extract_middle':
            return self._call_mapped_method(self.extract_middle_chars, df, params)

        # Text prefix/suffix operations
        elif operation_id == 'text_add_prefix':
            return self._call_mapped_method(self.add_prefix, df, params)
        elif operation_id == 'text_add_suffix':
            return self._call_mapped_method(self.add_suffix, df, params)

        # Replace values operation
        elif operation_id == 'replace_values':
            return self._call_mapped_method(self.replace_values, df, params)
        elif operation_id == 'standardize_missing_values':
            return self._call_mapped_method(self.standardize_missing_values, df, params)

        # Math transformations
        elif operation_id == 'math_round':
            return self._call_mapped_method(self.round_val, df, params)
        elif operation_id == 'math_ceil':
            return self._call_mapped_method(self.ceil_val, df, params)
        elif operation_id == 'math_floor':
            return self._call_mapped_method(self.floor_val, df, params)
        elif operation_id == 'math_abs':
            return self._call_mapped_method(self.abs_val, df, params)
        elif operation_id == 'math_sqrt':
            return self._call_mapped_method(self.sqrt_val, df, params)
        elif operation_id == 'math_square':
            return self._call_mapped_method(self.square_val, df, params)
        elif operation_id == 'math_log':
            return self._call_mapped_method(self.log_val, df, params)
        elif operation_id == 'math_log10':
            return self._call_mapped_method(self.log10_val, df, params)
        elif operation_id == 'math_exp':
            return self._call_mapped_method(self.exp_val, df, params)
        elif operation_id == 'math_modulo':
            return self._call_mapped_method(self.modulo, df, params)
        elif operation_id == 'math_power':
            return self._call_mapped_method(self.power, df, params)

        # DateTime transformations
        elif operation_id == 'datetime_year':
            return self._call_mapped_method(self.extract_year, df, params)
        elif operation_id == 'datetime_month':
            return self._call_mapped_method(self.extract_month, df, params)
        elif operation_id == 'datetime_day':
            return self._call_mapped_method(self.extract_day, df, params)
        elif operation_id == 'datetime_hour':
            return self._call_mapped_method(self.extract_hour, df, params)
        elif operation_id == 'datetime_minute':
            return self._call_mapped_method(self.extract_minute, df, params)
        elif operation_id == 'datetime_second':
            return self._call_mapped_method(self.extract_second, df, params)
        elif operation_id == 'datetime_weekday':
            return self._call_mapped_method(self.extract_weekday, df, params)
        elif operation_id == 'datetime_quarter':
            return self._call_mapped_method(self.extract_quarter, df, params)
        elif operation_id == 'datetime_age_days':
            return self._call_mapped_method(self.age_days, df, params)
        elif operation_id == 'datetime_age_years':
            return self._call_mapped_method(self.age_years, df, params)
        elif operation_id == 'datetime_is_weekend':
            return self._call_mapped_method(self.is_weekend, df, params)
        elif operation_id == 'datetime_is_leap_year':
            return self._call_mapped_method(self.is_leap_year, df, params)
        elif operation_id == 'datetime_days_in_month':
            return self._call_mapped_method(self.days_in_month, df, params)

        # Statistical transformations
        elif operation_id == 'stat_zscore':
            return self._call_mapped_method(self.zscore_transform, df, params)
        elif operation_id == 'stat_percent_rank':
            return self._call_mapped_method(self.percent_rank_transform, df, params)
        elif operation_id == 'stat_rank':
            return self._call_mapped_method(self.rank_transform, df, params)
        elif operation_id == 'standardize_minmax':
            return self._call_mapped_method(self.minmax_normalize, df, params)

        # ML transformations
        elif operation_id == 'ml_anomaly_iforest':
            return self._call_mapped_method(self.ml_anomaly_iforest, df, params)
        elif operation_id == 'ml_anomaly_zscore':
            return self._call_mapped_method(self.ml_anomaly_zscore, df, params)
        elif operation_id == 'ml_anomaly_iqr':
            return self._call_mapped_method(self.ml_anomaly_iqr, df, params)
        elif operation_id == 'ml_anomaly_lof':
            return self._call_mapped_method(self.ml_anomaly_lof, df, params)
        elif operation_id == 'ml_outlier':
            return self.ml_outlier_detection(df, params['column'],
                                             params.get('output_col') or f"{params['column']}_outlier",
                                             params.get('method', 'iqr'))
        elif operation_id == 'ml_cluster':
            return self._call_mapped_method(self.ml_cluster, df, params, metrics_sink=params.get('_metrics_sink'))

        # ML Training operations
        elif operation_id == 'ml_train':
            return self._call_mapped_method(self.ml_train_model, df, params, metrics_sink=params.get('_metrics_sink'))

        # Financial operations
        elif operation_id == 'financial_ratios':
            return self.financial_ratios(
                df, 
                params.get('mapping', {}), 
                params.get('ratios', []),
                **{k: v for k, v in params.items() if k not in ['mapping', 'ratios']}
            )
        elif operation_id == 'ifrs9_staging':
            out = self.ifrs9_staging(df, params.get('mapping', {}), params.get('thresholds', {}))
            sink = params.get('_metrics_sink')
            ead = (params.get('mapping') or {}).get('exposure')
            if sink is not None and "ifrs9_stage" in out.columns:
                aggs = [pl.len().alias("loans")]
                if ead and ead in out.columns:
                    aggs.append(pl.col(ead).cast(pl.Float64, strict=False).sum().round(2).alias("exposure"))
                if "ifrs9_ecl_amount" in out.columns:
                    aggs.append(pl.col("ifrs9_ecl_amount").sum().round(2).alias("ecl"))
                by = out.group_by("ifrs9_stage").agg(aggs).sort("ifrs9_stage").rename({"ifrs9_stage": "stage"})
                if "exposure" in by.columns and "ecl" in by.columns:
                    by = by.with_columns(pl.when(pl.col("exposure") != 0).then((pl.col("ecl") / pl.col("exposure") * 100).round(2))
                                         .otherwise(None).alias("coverage_pct"))
                sink["staging"] = {"loans": out.height, "by_stage": by.to_dicts(),
                                   **({"total_ecl": round(float(out["ifrs9_ecl_amount"].sum() or 0), 2)}
                                      if "ifrs9_ecl_amount" in out.columns else {})}
            return out
        elif operation_id == 'ifrs9_provision_matrix':
            from caatmaster.services.ifrs9_service import IFRS9Service
            return IFRS9Service().provision_matrix(
                df, params.get('mapping', {}), params.get('buckets') or [],
                reporting_date=params.get('reporting_date') or None,
                forward_looking_adjustment_pct=float(params.get('forward_looking_adjustment_pct') or 0.0),
                booked_allowance=params.get('booked_allowance') if params.get('booked_allowance') not in ("", None) else None,
                tolerance_pct=float(params.get('tolerance_pct') if params.get('tolerance_pct') is not None else 5.0),
                metrics_sink=params.get('_metrics_sink'))
        elif operation_id == 'ifrs9_scenario_ecl':
            return self.ifrs9_scenario_ecl(
                df, params.get('mapping', {}), params.get('weights'),
                params.get('variance_threshold_pct', 20.0)
            )
        elif operation_id == 'reshape_statement_to_concepts':
            return self.reshape_statement_to_concepts(
                df,
                params.get('account_col'),
                params.get('value_cols', []),
                period_col=params.get('period_col'),
                account_concept_map=params.get('account_concept_map', {})
            )

        # SOX operations
        elif operation_id in ('ifrs_map_accounts', 'ifrs_financial_statements', 'ifrs_consolidate', 'ifrs_disclosure_agreement'):
            from caatmaster.core import ifrs_statements as fs
            sink = params.get('_metrics_sink')
            tol = float(params.get('tolerance') or 0)
            if operation_id == 'ifrs_map_accounts':
                return fs.map_accounts(df, params.get('account_column'), params.get('balance_column'),
                                       params.get('mapping') or {}, name_column=params.get('name_column') or None,
                                       tolerance=tol, metrics_sink=sink)
            if operation_id == 'ifrs_financial_statements':
                return fs.build_statements(df, params.get('balance_column'), params.get('prior_balance_column') or None,
                                           tolerance=float(params.get('tolerance', 0.5) or 0), metrics_sink=sink)
            if operation_id == 'ifrs_consolidate':
                ic = params.get('intercompany_accounts') or []
                return fs.consolidate(df, params.get('entity_column'), params.get('account_column'), params.get('balance_column'),
                                      name_column=params.get('name_column') or None, eliminations=params.get('eliminations') or [],
                                      intercompany_accounts=[ic] if isinstance(ic, str) else ic,
                                      tolerance=float(params.get('tolerance', 0.5) or 0), metrics_sink=sink)
            return fs.agree_disclosures(df, params.get('disclosed') or [], tolerance=float(params.get('tolerance', 0.5) or 0),
                                        metrics_sink=sink)
        elif operation_id in ('sox_control_evaluation', 'isa505_confirmations', 'isa550_related_parties',
                              'isa560_subsequent_events', 'isa600_group_scoping'):
            from caatmaster.services import audit_workflows as aw
            sink = params.get('_metrics_sink')
            if operation_id == 'sox_control_evaluation':
                return aw.control_evaluation(df, params.get('mapping') or {}, params.get('materiality'),
                                             params.get('significant_threshold'), params.get('sample_sizes') or {}, metrics_sink=sink)
            if operation_id == 'isa505_confirmations':
                return aw.confirmation_tracking(df, params.get('mapping') or {}, params.get('as_of_date') or None,
                                                float(params.get('chase_after_days', 14) or 0), float(params.get('tolerance', 0.5) or 0),
                                                params.get('population_total'), params.get('letter_template') or None, metrics_sink=sink)
            if operation_id == 'isa550_related_parties':
                return aw.related_party_match(df, params.get('name_column'), params.get('parties') or [],
                                              params.get('identifier_column') or None, params.get('amount_column') or None, metrics_sink=sink)
            if operation_id == 'isa560_subsequent_events':
                kw = params.get('keywords')
                return aw.subsequent_events(df, params.get('date_column'), params.get('year_end'), params.get('review_to'),
                                            params.get('amount_column') or None, params.get('threshold'),
                                            params.get('description_column') or None, kw if kw else None,
                                            params.get('related_date_column') or None, metrics_sink=sink)
            mc = params.get('measure_columns') or []
            return aw.group_scoping(df, params.get('component_column'), [mc] if isinstance(mc, str) else mc,
                                    params.get('group_materiality'), float(params.get('significance_pct', 15) or 15),
                                    float(params.get('coverage_target_pct', 70) or 70),
                                    float(params.get('component_materiality_pct', 60) or 60),
                                    params.get('scoped_in_column') or None, metrics_sink=sink)
        elif operation_id.startswith('rules_'):
            from caatmaster.core import compliance_rule_library as crl
            return crl.run_library_step(df, operation_id[len('rules_'):], params.get('mapping') or {},
                                        params.get('params') or {}, metrics_sink=params.get('_metrics_sink'))
        elif operation_id == 'altman_z_score':
            from caatmaster.services.financial_service import FinancialService
            return FinancialService().calculate_altman_z_score(df, params.get('mapping') or {},
                                                               is_public=params.get('model') == 'public')
        elif operation_id == 'vertical_analysis':
            from caatmaster.services.financial_service import FinancialService
            cols = params.get('columns') or []
            cols = [cols] if isinstance(cols, str) else cols
            text = [c for c in [params.get('base_column')] + cols if c in df.columns and not df.schema[c].is_numeric()]
            if text:
                raise ValueError("Vertical analysis: these columns aren't numbers: " + ", ".join(text)
                                 + ". Convert them first (Number cleaning)")
            out = FinancialService().calculate_vertical_analysis(df, params.get('base_column'), [cols] if isinstance(cols, str) else cols)
            return out.with_columns([(pl.col(c) * 100).round(2) for c in out.columns if c.startswith('v_perc_') and c not in df.columns])
        elif operation_id == 'horizontal_analysis':
            from caatmaster.services.financial_service import FinancialService
            cols = params.get('columns') or []
            cols = [cols] if isinstance(cols, str) else cols
            text = [c for c in cols if c in df.columns and not df.schema[c].is_numeric()]
            if text:
                raise ValueError("Horizontal analysis: these columns aren't numbers: " + ", ".join(text)
                                 + ". Convert them first (Number cleaning)")
            out = FinancialService().calculate_horizontal_analysis(df, params.get('period_column'), [cols] if isinstance(cols, str) else cols)
            return out.with_columns([(pl.col(c) * 100).round(2) for c in out.columns if c.startswith('h_trend_') and c not in df.columns])
        elif operation_id == 'analytical_expectation':
            from caatmaster.services.analytical_procedures import analytical_expectation
            cc = params.get('comparison_columns') or []
            return analytical_expectation(
                df, params.get('actual_column'), params.get('method', 'prior_year'),
                [cc] if isinstance(cc, str) else list(cc),
                threshold_amount=params.get('threshold_amount'), threshold_pct=params.get('threshold_pct'),
                adjustment_pct=params.get('adjustment_pct') or 0, account_column=params.get('account_column') or None,
                metrics_sink=params.get('_metrics_sink'))
        elif operation_id == 'sox_sod_analysis':
            from caatmaster.services.sox_service import SoxService
            wd = params.get('window_days')
            return SoxService().analyze_sod_conflicts(
                df, params.get('user_column'), params.get('action_column'), params.get('conflicts', []),
                object_col=params.get('object_column') or None, date_col=params.get('date_column') or None,
                window_days=float(wd) if wd not in (None, "") else None,
                mitigations=params.get('mitigations') or None, metrics_sink=params.get('_metrics_sink'))
        elif operation_id == 'coso_risk_heatmap':
            return self.coso_risk_heatmap(
                df,
                params.get('category_column'),
                params.get('risk_score_column'),
                params.get('mapping', {})
            )
        elif operation_id == 'sox_access_review':
            return self.sox_access_review(
                df,
                params.get('status_column'),
                params.get('terminated_values'),
                params.get('activity_date_column'),
                params.get('termination_date_column'),
            )
        elif operation_id == 'ias36_implied_growth_rate':
            return self.ias36_implied_growth_rate(
                df,
                params.get('carrying_value_column'),
                params.get('discount_rate_column'),
                params.get('cash_flow_columns', []),
                params.get('benchmark_growth_column'),
                params.get('benchmark_growth_value'),
                params.get('flag_threshold_pp', 2.0),
            )
        elif operation_id == 'ifrs16_lease_liability':
            from caatmaster.services.ifrs16_service import IFRS16Service
            return IFRS16Service().calculate_lease_liability(
                df, params.get('mapping', {}), params.get('threshold_bps', 50.0),
                payment_timing=params.get('payment_timing') or 'arrears',
                tolerance_pct=params.get('tolerance_pct', 1.0), metrics_sink=params.get('_metrics_sink'))
        elif operation_id == 'ifrs15_margin_cusum':
            return self.ifrs15_margin_cusum(
                df,
                params.get('revenue_column'),
                params.get('cost_column'),
                params.get('date_column'),
                params.get('group_column'),
                params.get('k_multiplier', 0.5),
                params.get('h_multiplier', 4.0),
            )
        elif operation_id == 'ifrs15_timing_gap':
            return self.ifrs15_timing_gap(
                df,
                params.get('revenue_date_column'),
                params.get('delivery_date_column'),
                params.get('threshold_days', 0),
            )
        elif operation_id == 'ias37_provision_trend':
            return self.ias37_provision_trend(
                df, params.get('mapping', {}), params.get('change_threshold_pct', 30.0)
            )
        elif operation_id == 'ias2_nrv_writedown':
            return self.ias2_nrv_writedown(
                df, params.get('mapping', {}), params.get('tolerance_pct', 0.0)
            )
        elif operation_id == 'ias21_fx_rate_check':
            return self.ias21_fx_rate_check(
                df, params.get('mapping', {}), params.get('tolerance_pct', 1.0)
            )
        elif operation_id == 'ias12_dta_recoverability':
            return self.ias12_dta_recoverability(
                df, params.get('mapping', {}), params.get('benchmark_profit_column'),
                params.get('benchmark_profit_value'), params.get('flag_threshold_pct', 20.0)
            )

        # Audit transformations
        elif operation_id == 'audit_benford_law':
            return self._call_mapped_method(self.audit_benford_law, df, params)

        # AI transformations — ai_manager is threaded through so these can
        # make real LLM calls (see services.ai_service.batched_ai_map).
        elif operation_id == 'ai_explain':
            return self._call_mapped_method(self.ai_explain_column, df, params, ai_manager=params.get('_ai_manager'))
        elif operation_id == 'ai_sentiment':
            return self._call_mapped_method(self.ai_sentiment_analysis, df, params, ai_manager=params.get('_ai_manager'))
        elif operation_id == 'ai_extract':
            return self._call_mapped_method(self.ai_entity_extraction, df, params, ai_manager=params.get('_ai_manager'))
        elif operation_id == 'ai_pattern_learn':
            return self._call_mapped_method(self.ai_pattern_learning, df, params, ai_manager=params.get('_ai_manager'))
        elif operation_id == 'ai_classify':
            return self._call_mapped_method(self.ai_classify, df, params, ai_manager=params.get('_ai_manager'))
        elif operation_id == 'ai_summarize':
            return self._call_mapped_method(self.ai_summarize, df, params, ai_manager=params.get('_ai_manager'))
        elif operation_id == 'ai_enrich':
            return self._call_mapped_method(self.ai_enrich, df, params, ai_manager=params.get('_ai_manager'))
        elif operation_id == 'ai_generate_column':
            return self._call_mapped_method(self.ai_generate_column, df, params)

        # ML Classification & Prediction
        elif operation_id == 'ml_classify':
            return self._call_mapped_method(self.ml_classify, df, params, metrics_sink=params.get('_metrics_sink'))
        elif operation_id == 'ml_risk_score':
            return self._call_mapped_method(self.ml_risk_score, df, params, metrics_sink=params.get('_metrics_sink'))
        elif operation_id == 'ml_predict':
            return self._call_mapped_method(self.ml_predict, df, params, metrics_sink=params.get('_metrics_sink'))

        # Supervised Learning - Regression
        elif operation_id == 'ml_linear_regression':
            return self._call_mapped_method(self.ml_linear_regression, df, params, metrics_sink=params.get('_metrics_sink'))
        elif operation_id == 'ml_glm':
            return self._call_mapped_method(self.ml_glm, df, params, metrics_sink=params.get('_metrics_sink'))

        # Supervised Learning - Tree-based
        elif operation_id == 'ml_decision_tree':
            return self._call_mapped_method(self.ml_decision_tree, df, params, metrics_sink=params.get('_metrics_sink'))
        elif operation_id == 'ml_random_forest':
            return self._call_mapped_method(self.ml_random_forest, df, params, metrics_sink=params.get('_metrics_sink'))
        elif operation_id == 'ml_gradient_boosting':
            return self._call_mapped_method(self.ml_gradient_boosting, df, params, metrics_sink=params.get('_metrics_sink'))
        elif operation_id == 'ml_xgboost':
            return self._call_mapped_method(self.ml_xgboost, df, params, metrics_sink=params.get('_metrics_sink'))
        elif operation_id == 'ml_lightgbm':
            return self._call_mapped_method(self.ml_lightgbm, df, params, metrics_sink=params.get('_metrics_sink'))

        # Unsupervised Learning - Clustering
        elif operation_id == 'ml_dbscan':
            return self._call_mapped_method(self.ml_dbscan, df, params, metrics_sink=params.get('_metrics_sink'))
        elif operation_id == 'ml_gmm':
            return self._call_mapped_method(self.ml_gmm, df, params, metrics_sink=params.get('_metrics_sink'))

        # Time Series
        elif operation_id == 'ml_arima':
            return self._call_mapped_method(self.ml_arima, df, params, metrics_sink=params.get('_metrics_sink'))
        elif operation_id == 'ml_ets':
            return self._call_mapped_method(self.ml_ets, df, params, metrics_sink=params.get('_metrics_sink'))

        # Audit transformations
        elif operation_id == 'audit_flag_rows':
            return self._call_mapped_method(self.flag_rows, df, params)
        elif operation_id == 'audit_duplicate_detection':
            return self._call_mapped_method(self.audit_duplicate_detection, df, params)
        elif operation_id == 'audit_gap_analysis':
            return self._call_mapped_method(self.audit_gap_analysis, df, params, metrics_sink=params.get('_metrics_sink'))
        elif operation_id == 'sample_evaluation_mus':
            from caatmaster.services.audit_sampling import evaluate_mus
            return evaluate_mus(df, params['book_column'], params['audited_column'], params.get('population_book_value'),
                                params.get('sample_size') or None, float(params.get('confidence_pct') or 95.0),
                                params.get('tolerable_misstatement'), metrics_sink=params.get('_metrics_sink'))
        elif operation_id == 'sample_evaluation_attributes':
            from caatmaster.services.audit_sampling import evaluate_attributes
            return evaluate_attributes(df, params['deviation_column'], float(params.get('confidence_pct') or 95.0),
                                       params.get('tolerable_rate_pct'), params.get('population_size') or None,
                                       metrics_sink=params.get('_metrics_sink'))
        elif operation_id == 'sample_evaluation_cvs':
            from caatmaster.services.audit_sampling import evaluate_classical
            return evaluate_classical(df, params['book_column'], params['audited_column'], int(params['population_size']),
                                      float(params['population_book_total']), params.get('selection_method', ''),
                                      params.get('method') or 'difference', float(params.get('confidence_pct') or 95.0),
                                      params.get('tolerable_misstatement'), metrics_sink=params.get('_metrics_sink'))
        elif operation_id == 'tb_integrity_check':
            return self._call_mapped_method(self.tb_integrity_check, df, params, metrics_sink=params.get('_metrics_sink'))
        elif operation_id == 'audit_sequence_check':
            return self._call_mapped_method(self.audit_sequence_check, df, params)
        elif operation_id == 'audit_outlier_detection':
            return self._call_mapped_method(self.audit_outlier_detection, df, params)
        elif operation_id == 'audit_round_numbers':
            return self._call_mapped_method(self.audit_round_numbers, df, params)

        # Statistics group operations
        elif operation_id == 'stat_add_group_stats':
            return self._call_mapped_method(self.stat_add_group_stats, df, params)
        elif operation_id == 'stat_quick_stats':
            return self._call_mapped_method(self.quick_stats, df, params)
        elif operation_id == 'field_statistics':
            return self._call_mapped_method(self.field_statistics, df, params)

        # Column operations
        elif operation_id == 'column_rename':
            return self._call_mapped_method(self.rename_col, df, params)

        # Split operations
        elif operation_id == 'split_comma':
            return self._call_mapped_method(self.split_column, df, params, delimiter=',')
        elif operation_id == 'split_space':
            return self._call_mapped_method(self.split_column, df, params, delimiter=' ')
        elif operation_id == 'split_semicolon':
            return self._call_mapped_method(self.split_column, df, params, delimiter=';')
        elif operation_id == 'split_pipe':
            return self._call_mapped_method(self.split_column, df, params, delimiter='|')
        elif operation_id == 'split_custom':
            return self._call_mapped_method(self.split_column, df, params)

        # New column/table operations
        elif operation_id == 'split_columns_by_delimiter':
            return self._call_mapped_method(self.split_columns_by_delimiter, df, params)
        elif operation_id == 'split_into_rows':
            return self._call_mapped_method(self.split_into_rows, df, params)
        elif operation_id == 'custom_column_from_math':
            return self._call_mapped_method(self.custom_column_from_math, df, params)
        elif operation_id == 'calculated_columns':
            return self._call_mapped_method(self.calculated_columns, df, params)
        elif operation_id == 'choose_columns':
            return self._call_mapped_method(self.choose_columns, df, params)
        elif operation_id == 'add_index_column':
            return self._call_mapped_method(self.add_index_column, df, params)
        elif operation_id == 'change_dtype':
            return self._call_mapped_method(self.change_data_type_extended, df, params)
        elif operation_id == 'rename_columns':
            return self._call_mapped_method(self.rename_columns_bulk, df, params)
        elif operation_id == 'split_alphanumeric':
            return self._call_mapped_method(self.split_alphanumeric, df, params)
        elif operation_id == 'transpose':
            return self._call_mapped_method(self.transpose_table, df, params)
        elif operation_id == 'promote_row_header':
            return self.promote_row_as_header(df, params.get('row_index', 0))
        elif operation_id == 'demote_header_to_row':
            return self.demote_header_to_row(df)
        elif operation_id == 'remove_rows':
            return self.remove_rows(df, params.get('row_indices', []), params.get('remove', True))
        elif operation_id == 'filter_rows':
            return self.filter_rows_by_value(
                df,
                params.get('column'),
                params.get('operator'),
                params.get('value')
            )
        elif operation_id == 'join_datasets':
            return self._call_mapped_method(self.join_datasets, df, params)
        elif operation_id == 'append_datasets':
            return self._call_mapped_method(self.append_datasets, df, params)
        elif operation_id == 'compare_datasets':
            return self._call_mapped_method(self.compare_datasets, df, params)
        elif operation_id == 'fuzzy_match_datasets':
            return self._call_mapped_method(self.fuzzy_match_datasets, df, params)
        elif operation_id == 'forward_fill_column':
            return self._call_mapped_method(self.forward_fill_column, df, params)
        elif operation_id == 'combine_debit_credit':
            return self._call_mapped_method(self.combine_debit_credit, df, params)
        elif operation_id == 'extract_hierarchy_level':
            return self._call_mapped_method(self.extract_hierarchy_level, df, params)
        elif operation_id == 'map_column_values':
            return self._call_mapped_method(self.map_column_values, df, params)
        elif operation_id == 'select_n_rows':
            return self._call_mapped_method(self.select_n_rows, df, params)
        elif operation_id == 'query_sheet':
            return self._call_mapped_method(self.query_sheet, df, params)
        elif operation_id == 'filter_advanced':
            return self._call_mapped_method(self.apply_advanced_filter, df, params)
        elif operation_id == 'column_value_filter':
            return self._call_mapped_method(self.column_value_filter, df, params)

        # Aggregate operations (summary reports)
        elif operation_id == 'group_summary':
            return self._call_mapped_method(self.group_summary, df, params)
        elif operation_id == 'stratification':
            return self._call_mapped_method(self.stratification, df, params)
        elif operation_id == 'aging_analysis':
            return self._call_mapped_method(self.aging_analysis, df, params)
        elif operation_id == 'cross_tabulation':
            return self._call_mapped_method(self.cross_tabulation, df, params)
        elif operation_id == 'trend_analysis':
            return self._call_mapped_method(self.trend_analysis, df, params)
        elif operation_id == 'top_bottom':
            return self._call_mapped_method(self.top_bottom_items, df, params)
        elif operation_id == 'sampling':
            return self._call_mapped_method(self.sampling, df, params)

        # Pivot operations
        elif op_type == TransformationStepType.PIVOT:
            return self._call_mapped_method(self.pivot, df, params)
        elif op_type == TransformationStepType.UNPIVOT:
            return self._call_mapped_method(self.unpivot, df, params)

        # Filter operations
        elif op_type == TransformationStepType.FILTER:
            return self._call_mapped_method(self.filter_rows, df, params)

        # Sort operations
        elif op_type == TransformationStepType.SORT:
            return self._call_mapped_method(self.sort_rows, df, params)

        else:
            raise NotImplementedError(f"Operation '{operation_id}' of type '{op_type}' is not yet implemented.")

    # ============================================================================
    # TEXT TRANSFORMATION IMPLEMENTATIONS
    # ============================================================================

    def sql_query(self, df: pl.DataFrame, query: str, table_name: str = 'df',
                  parameters: Dict[str, Any] = None) -> pl.DataFrame:
        """Run a DuckDB SQL query against the dataframe (registered under
        `table_name`, 'df' by default) and return the result. Lets SQL
        transformations be recorded as an ordinary pipeline step alongside
        ribbon transformations, so they show up in Applied Steps and replay
        on refresh. `{{param_name}}` placeholders in the query are resolved
        against `parameters` (the project's query parameters) at each run,
        so the same recorded step adapts to a new engagement automatically."""
        if not query or not query.strip():
            raise ValueError("SQL query is empty.")
        if parameters:
            query = substitute_parameters(query, parameters)
        try:
            import duckdb
        except ImportError:
            raise ImportError("duckdb is required for SQL steps. Install it with: pip install duckdb")

        conn = duckdb.connect(':memory:')
        try:
            conn.register(table_name or 'df', df.to_pandas())
            result = conn.execute(query).fetchdf()
            return pl.from_pandas(result)
        finally:
            conn.close()

    def uppercase(self, df: pl.DataFrame, column: str, output_col: str) -> pl.DataFrame:
        """Convert text to uppercase"""
        return df.with_columns(pl.col(column).str.to_uppercase().alias(output_col))

    def lowercase(self, df: pl.DataFrame, column: str, output_col: str) -> pl.DataFrame:
        """Convert text to lowercase"""
        return df.with_columns(pl.col(column).str.to_lowercase().alias(output_col))

    def titlecase(self, df: pl.DataFrame, column: str, output_col: str) -> pl.DataFrame:
        """Convert text to title case"""
        return df.with_columns(pl.col(column).str.to_titlecase().alias(output_col))

    def trim(self, df: pl.DataFrame, column: str, output_col: str) -> pl.DataFrame:
        """Remove leading/trailing whitespace"""
        return df.with_columns(pl.col(column).str.strip_chars().alias(output_col))

    def extract_numbers(self, df: pl.DataFrame, column: str, output_col: str) -> pl.DataFrame:
        """Extract numbers from text"""
        return df.with_columns(
            pl.col(column).str.extract_all(r"\d+").list.join("").alias(output_col)
        )

    def extract_text(self, df: pl.DataFrame, column: str, output_col: str) -> pl.DataFrame:
        """Extract alphabetic text"""
        return df.with_columns(
            pl.col(column).str.replace_all(r"\d+", "", literal=True).str.strip_chars().alias(output_col)
        )

    def reverse_text(self, df: pl.DataFrame, column: str, output_col: str) -> pl.DataFrame:
        """Reverse text string"""
        return df.with_columns(
            pl.col(column).str.reverse().alias(output_col)
        )

    def text_length(self, df: pl.DataFrame, column: str, output_col: str) -> pl.DataFrame:
        """Get text length"""
        return df.with_columns(pl.col(column).str.len_bytes().alias(output_col))

    def hash_md5(self, df: pl.DataFrame, column: str, output_col: str) -> pl.DataFrame:
        """Create MD5 hash"""
        import hashlib
        return df.with_columns(
            pl.col(column).map_elements(
                lambda x: hashlib.md5(str(x).encode()).hexdigest() if x is not None else None,
                return_dtype=pl.Utf8
            ).alias(output_col)
        )

    def soundex(self, df: pl.DataFrame, column: str, output_col: str) -> pl.DataFrame:
        """Create Soundex code"""
        def soundex_code(word):
            if not word:
                return "0000"
            word = str(word).upper()[:4]
            mapping = {"BFPV": "1", "CGJKQSXZ": "2", "DT": "3", "L": "4", "MN": "5", "R": "6"}
            result = [word[0]]
            prev = ""
            for char in word[1:]:
                for letters, code in mapping.items():
                    if char in letters and code != prev:
                        result.append(code)
                        prev = code
                        break
            return (''.join(result) + "000")[:4]

        return df.with_columns(
            pl.col(column).map_elements(soundex_code, return_dtype=pl.Utf8).alias(output_col)
        )

    # ============================================================================
    # MATH TRANSFORMATION IMPLEMENTATIONS
    # ============================================================================

    def round_val(self, df: pl.DataFrame, column: str, output_col: str, decimals: int = 2) -> pl.DataFrame:
        """Round numbers"""
        return df.with_columns(pl.col(column).round(decimals).alias(output_col))

    def ceil_val(self, df: pl.DataFrame, column: str, output_col: str) -> pl.DataFrame:
        """Ceiling (round up)"""
        return df.with_columns(pl.col(column).ceil().alias(output_col))

    def floor_val(self, df: pl.DataFrame, column: str, output_col: str) -> pl.DataFrame:
        """Floor (round down)"""
        return df.with_columns(pl.col(column).floor().alias(output_col))

    def abs_val(self, df: pl.DataFrame, column: str, output_col: str) -> pl.DataFrame:
        """Absolute value"""
        return df.with_columns(pl.col(column).abs().alias(output_col))

    def sqrt_val(self, df: pl.DataFrame, column: str, output_col: str) -> pl.DataFrame:
        """Square root"""
        return df.with_columns((pl.col(column) ** 0.5).alias(output_col))

    def square_val(self, df: pl.DataFrame, column: str, output_col: str) -> pl.DataFrame:
        """Square"""
        return df.with_columns((pl.col(column) ** 2).alias(output_col))

    def log_val(self, df: pl.DataFrame, column: str, output_col: str) -> pl.DataFrame:
        """Natural logarithm"""
        return df.with_columns(pl.col(column).log().alias(output_col))

    def log10_val(self, df: pl.DataFrame, column: str, output_col: str) -> pl.DataFrame:
        """Base-10 logarithm"""
        return df.with_columns(pl.col(column).log10().alias(output_col))

    def exp_val(self, df: pl.DataFrame, column: str, output_col: str) -> pl.DataFrame:
        """Exponential (e^x)"""
        return df.with_columns(pl.col(column).exp().alias(output_col))

    # ============================================================================
    # TRIGONOMETRIC TRANSFORMATION IMPLEMENTATIONS
    # ============================================================================

    # ============================================================================
    # DATETIME TRANSFORMATION IMPLEMENTATIONS
    # ============================================================================

    def _ensure_datetime(self, df: pl.DataFrame, column: str):
        """Ensure column is datetime type"""
        col_dtype = df[column].dtype

        # If already datetime type, return as is
        if isinstance(col_dtype, pl.Datetime) or isinstance(col_dtype, pl.Date):
            return df[column]

        # If string type, convert to datetime
        if col_dtype == pl.Utf8:
            return df[column].str.to_datetime()

        # For other types, try to convert
        return df[column].cast(pl.Datetime)

    def extract_year(self, df: pl.DataFrame, column: str, output_col: str) -> pl.DataFrame:
        """Extract year"""
        dates = self._ensure_datetime(df, column)
        return df.with_columns(dates.dt.year().alias(output_col))

    def extract_month(self, df: pl.DataFrame, column: str, output_col: str) -> pl.DataFrame:
        """Extract month (1-12)"""
        dates = self._ensure_datetime(df, column)
        return df.with_columns(dates.dt.month().alias(output_col))

    def extract_day(self, df: pl.DataFrame, column: str, output_col: str) -> pl.DataFrame:
        """Extract day of month"""
        dates = self._ensure_datetime(df, column)
        return df.with_columns(dates.dt.day().alias(output_col))

    def extract_hour(self, df: pl.DataFrame, column: str, output_col: str) -> pl.DataFrame:
        """Extract hour"""
        dates = self._ensure_datetime(df, column)
        return df.with_columns(dates.dt.hour().alias(output_col))

    def extract_minute(self, df: pl.DataFrame, column: str, output_col: str) -> pl.DataFrame:
        """Extract minute"""
        dates = self._ensure_datetime(df, column)
        return df.with_columns(dates.dt.minute().alias(output_col))

    def extract_second(self, df: pl.DataFrame, column: str, output_col: str) -> pl.DataFrame:
        """Extract second"""
        dates = self._ensure_datetime(df, column)
        return df.with_columns(dates.dt.second().alias(output_col))

    def extract_weekday(self, df: pl.DataFrame, column: str, output_col: str) -> pl.DataFrame:
        """Extract weekday (0=Monday, 6=Sunday)"""
        dates = self._ensure_datetime(df, column)
        return df.with_columns(dates.dt.weekday().alias(output_col))

    def extract_quarter(self, df: pl.DataFrame, column: str, output_col: str) -> pl.DataFrame:
        """Extract quarter (1-4)"""
        dates = self._ensure_datetime(df, column)
        return df.with_columns(dates.dt.quarter().alias(output_col))

    def age_days(self, df: pl.DataFrame, column: str, output_col: str) -> pl.DataFrame:
        """Calculate age in days from today"""
        from datetime import datetime
        today = datetime.now()
        dates = self._ensure_datetime(df, column)
        return df.with_columns(
            (pl.lit(today).cast(pl.Datetime()) - dates.cast(pl.Datetime())).dt.total_days().abs().alias(output_col)
        )

    def age_years(self, df: pl.DataFrame, column: str, output_col: str) -> pl.DataFrame:
        """Calculate age in years from today"""
        days_col = f"_temp_days_{column}"
        dates = self._ensure_datetime(df, column)
        today = datetime.now()
        temp_df = df.with_columns(
            (pl.lit(today).cast(pl.Datetime()) - dates.cast(pl.Datetime())).dt.total_days().abs().alias(days_col)
        )
        return temp_df.with_columns(
            (pl.col(days_col) / 365.25).cast(pl.Int64).alias(output_col)
        ).drop(days_col)

    def is_weekend(self, df: pl.DataFrame, column: str, output_col: str) -> pl.DataFrame:
        """Check if date is weekend"""
        dates = self._ensure_datetime(df, column)
        weekday = dates.dt.weekday()
        return df.with_columns(((weekday == 6) | (weekday == 7)).alias(output_col))

    def is_leap_year(self, df: pl.DataFrame, column: str, output_col: str) -> pl.DataFrame:
        """Check if year is leap year"""
        dates = self._ensure_datetime(df, column)
        year = dates.dt.year()
        return df.with_columns(((year % 4 == 0) & ((year % 100 != 0) | (year % 400 == 0))).alias(output_col))

    def days_in_month(self, df: pl.DataFrame, column: str, output_col: str) -> pl.DataFrame:
        """Get days in month using native polars method"""
        dates = self._ensure_datetime(df, column)
        return df.with_columns(
            dates.dt.days_in_month().alias(output_col)
        )

    # ============================================================================
    # STATISTICAL TRANSFORMATION IMPLEMENTATIONS
    # ============================================================================

    def zscore_transform(self, df: pl.DataFrame, column: str, output_col: str) -> pl.DataFrame:
        """Calculate z-score"""
        col = pl.col(column)
        mean = df[column].mean()
        std = df[column].std()
        if std == 0:
            std = 1
        return df.with_columns(((col - mean) / std).alias(output_col))

    def percent_rank_transform(self, df: pl.DataFrame, column: str, output_col: str) -> pl.DataFrame:
        """Calculate percent rank (0.0-1.0). This polars version's rank()
        has no pct= keyword, so it's computed manually as rank / row count."""
        return df.with_columns(
            (pl.col(column).rank("average") / pl.len()).alias(output_col)
        )

    def rank_transform(self, df: pl.DataFrame, column: str, output_col: str) -> pl.DataFrame:
        """Calculate rank"""
        return df.with_columns(pl.col(column).rank("average").alias(output_col))

    # ============================================================================
    # ML TRANSFORMATION IMPLEMENTATIONS
    # ============================================================================

    def ml_anomaly_iforest(self, df: pl.DataFrame, column: str, contamination: float = 0.1,
                            n_estimators: int = 100, max_samples="auto") -> pl.DataFrame:
        """Detect anomalies in a single column using scikit-learn's
        IsolationForest. Trains a fresh, unsaved model against this column
        only, for a quick one-off screen; a persistent, reusable,
        multivariate model belongs in the ML Models view's Train Model
        workflow instead."""
        from sklearn.ensemble import IsolationForest
        col_data = df[column].to_numpy().reshape(-1, 1)
        if len(col_data) < 2:
            return df.with_columns([
                pl.lit(False).alias(f"{column}_is_anomaly"),
                pl.lit(None, dtype=pl.Float64).alias(f"{column}_anomaly_score"),
            ])

        model = IsolationForest(contamination=contamination, n_estimators=n_estimators,
                                 max_samples=max_samples, random_state=42)
        predictions = model.fit_predict(col_data)
        # score_samples is lower for more anomalous points; negate so this
        # column keeps the same "higher = more anomalous" convention every
        # other technique in this file uses.
        scores = -model.score_samples(col_data)

        return df.with_columns([
            pl.Series(name=f"{column}_is_anomaly", values=(predictions == -1)),
            pl.Series(name=f"{column}_anomaly_score", values=scores)
        ])

    def ml_anomaly_zscore(self, df: pl.DataFrame, column: str, threshold: float = 3.0,
                           direction: str = "both") -> pl.DataFrame:
        """Anomaly detection using Z-score. direction narrows which side of
        the mean counts as anomalous - "above" flags only unusually large
        values (e.g. inflated expense claims), "below" only unusually small
        ones, "both" (the default) either. The dialog exposed this choice
        before the underlying method actually implemented it, which meant
        picking "Above Mean Only" silently had no effect on the value
        actually written to the dataset - the same class of mismatch fixed
        for Isolation Forest and LOF elsewhere in this file."""
        import numpy as np
        col_data = df[column].to_numpy()
        mean = np.mean(col_data)
        std = np.std(col_data)
        if std == 0:
            std = 1
        zscore = (col_data - mean) / std
        if direction == "above":
            is_outlier = zscore > threshold
        elif direction == "below":
            is_outlier = zscore < -threshold
        else:
            is_outlier = np.abs(zscore) > threshold
        return df.with_columns([
            pl.Series(name=f"{column}_is_outlier", values=is_outlier),
            pl.Series(name=f"{column}_zscore", values=zscore)
        ])

    def ml_anomaly_iqr(self, df: pl.DataFrame, column: str, multiplier: float = 1.5) -> pl.DataFrame:
        """Anomaly detection using IQR"""
        col_data = df[column].to_numpy()
        Q1 = np.percentile(col_data, 25)
        Q3 = np.percentile(col_data, 75)
        IQR = Q3 - Q1
        lower_bound = Q1 - multiplier * IQR
        upper_bound = Q3 + multiplier * IQR
        is_outlier = (col_data < lower_bound) | (col_data > upper_bound)
        iqr_distance = np.abs(col_data - (Q3 + Q1) / 2)
        return df.with_columns([
            pl.Series(name=f"{column}_is_outlier", values=is_outlier),
            pl.Series(name=f"{column}_iqr_distance", values=iqr_distance)
        ])

    def ml_anomaly_lof(self, df: pl.DataFrame, column: str, n_neighbors: int = 20,
                        contamination: float = 0.1) -> pl.DataFrame:
        """Detect anomalies in a single column using scikit-learn's
        LocalOutlierFactor with novelty=False, which scores a fixed,
        already-collected population for its own internal outliers (as
        opposed to novelty=True, used by the ML Models view's trainable
        models to judge new data against a population already seen).
        n_neighbors is capped at one less than the population size, since
        scikit-learn requires strictly fewer neighbors than there are
        samples. contamination sets the expected flagged fraction, matching
        Isolation Forest's own parameter above rather than scikit-learn's
        'auto' default."""
        from sklearn.neighbors import LocalOutlierFactor
        col_data = df[column].to_numpy().reshape(-1, 1)
        n = len(col_data)
        if n < 2:
            return df.with_columns([
                pl.lit(False).alias(f"{column}_is_outlier"),
                pl.lit(None, dtype=pl.Float64).alias(f"{column}_lof_score"),
            ])

        k = max(1, min(n_neighbors, n - 1))
        model = LocalOutlierFactor(n_neighbors=k, contamination=contamination)
        predictions = model.fit_predict(col_data)
        # negative_outlier_factor_ is lower (more negative) for more
        # anomalous points; negate so this column keeps the same
        # "higher = more anomalous" convention every other technique here uses.
        scores = -model.negative_outlier_factor_

        return df.with_columns([
            pl.Series(name=f"{column}_is_outlier", values=(predictions == -1)),
            pl.Series(name=f"{column}_lof_score", values=scores)
        ])

    def ml_outlier_detection(self, df: pl.DataFrame, column: str, output_col: str, method: str = 'iqr') -> pl.DataFrame:
        """General outlier detection.

        ml_anomaly_zscore()/ml_anomaly_iqr() don't take an output_col
        parameter; they always name their flag column
        f"{column}_is_outlier". Renames that fixed-name column to the
        caller's requested output_col afterward instead."""
        fixed_col = f"{column}_is_outlier"
        if method == 'zscore':
            result = self.ml_anomaly_zscore(df, column=column, threshold=3.0)
        else:
            result = self.ml_anomaly_iqr(df, column=column, multiplier=1.5)
        if output_col != fixed_col:
            result = result.rename({fixed_col: output_col})
        return result

    def ml_clustering(self, df: pl.DataFrame, column: str, output_col: str, n_clusters: int = 3) -> pl.DataFrame:
        """K-Means clustering - simplified"""
        import numpy as np
        col_data = df[column].to_numpy().reshape(-1, 1)
        means = np.mean(col_data, axis=0)
        stds = np.std(col_data, axis=0)
        if stds == 0:
            stds = 1
        normalized = (col_data - means) / stds

        np.random.seed(42)
        centers = normalized[np.random.choice(len(normalized), n_clusters, replace=False)]

        distances = np.zeros((len(normalized), n_clusters))
        for i in range(n_clusters):
            distances[:, i] = np.linalg.norm(normalized - centers[i], axis=1)
        labels = np.argmin(distances, axis=1)

        return df.with_columns(pl.Series(name=output_col, values=labels))

    def ml_train_model(self, df: pl.DataFrame, model_name: str, algorithm: str, features: List[str],
                      target: str, test_split: float = 0.2, random_seed: int = 42,
                      metrics_sink: Optional[dict] = None) -> pl.DataFrame:
        """
        Train an ML model and save it for later use.
        This operation doesn't modify the dataframe but saves a trained model.
        """
        try:
            from sklearn.model_selection import train_test_split
            from sklearn.metrics import accuracy_score, confusion_matrix
            import joblib
            import os
        except ImportError:
            raise ImportError("scikit-learn and joblib are required for ML training")

        # Prepare data
        X = df.select(features).to_pandas()
        y = df[target].to_pandas()

        # Split data
        X_train, X_test, y_train, y_test = train_test_split(
            X, y, test_size=test_split, random_state=random_seed
        )

        # Select and train model
        if algorithm == "random_forest":
            from sklearn.ensemble import RandomForestClassifier
            model = RandomForestClassifier(random_state=random_seed)
        elif algorithm == "logistic_regression":
            from sklearn.linear_model import LogisticRegression
            model = LogisticRegression(random_state=random_seed)
        elif algorithm == "svm":
            from sklearn.svm import SVC
            model = SVC(random_state=random_seed)
        elif algorithm == "gradient_boosting":
            from sklearn.ensemble import GradientBoostingClassifier
            model = GradientBoostingClassifier(random_state=random_seed)
        else:
            raise ValueError(f"Unsupported algorithm: {algorithm}")

        # Train model
        model.fit(X_train, y_train)

        # Evaluate model
        y_pred = model.predict(X_test)
        accuracy = accuracy_score(y_test, y_pred)

        # Save model
        from caatmaster.paths import models_dir
        model_dir = models_dir()
        model_path = model_dir / f"{model_name}.joblib"
        joblib.dump(model, model_path)

        if metrics_sink is not None:
            classes = sorted(set(y_test.tolist()) | set(y_pred.tolist()))
            y_proba, proba_classes = None, None
            if hasattr(model, 'predict_proba'):
                y_proba = model.predict_proba(X_test)
                proba_classes = model.classes_
            self._capture_classification_metrics(metrics_sink, algorithm.replace('_', ' ').title(),
                                                  y_test, y_pred, classes, y_proba=y_proba, proba_classes=proba_classes)
            metrics_sink['model_name'] = model_name
            metrics_sink['model_path'] = str(model_path)
            metrics_sink['train_rows'] = int(len(X_train))
            metrics_sink['test_rows'] = int(len(X_test))
            self._capture_feature_importance(metrics_sink, features, getattr(model, 'feature_importances_', None))

        return df  # Return unchanged dataframe

    # ============================================================================
    # FINANCIAL TRANSFORMATION IMPLEMENTATIONS
    # ============================================================================

    def financial_ratios(self, df: pl.DataFrame, mapping: Dict[str, str], ratios: List[str], **kwargs) -> pl.DataFrame:
        """Calculate financial ratios and advanced analysis"""
        from caatmaster.services.financial_service import FinancialService
        service = FinancialService()

        # Multiple per-statement-type sources (row-oriented and/or
        # column-oriented, possibly different datasets each) - combine
        # into one wide, period-aligned base table up front, then treat
        # it exactly like a normal single dataset from here on (identity
        # mapping, and dataset_mapping/all_datasets forced empty so the
        # buggy calculate_ratios_multi_dataset cross-dataset path below
        # is never reached - see build_ratio_base's docstring for why).
        statement_specs = kwargs.get('statement_specs')
        if statement_specs:
            name_to_df = kwargs.get('name_to_df', {})
            df, _ratio_base_report = self.build_ratio_base(name_to_df, statement_specs)
            mapping = {col: col for col in df.columns if col != 'period'}
            dataset_mapping = {}
            all_datasets = {}
        else:
            # Check for multi-dataset mode (legacy: per-concept column
            # picked directly from a different already-wide dataset)
            dataset_mapping = kwargs.get('dataset_mapping', {})
            all_datasets = kwargs.get('all_datasets', {})

        # Fixed/manual values for concepts that aren't present as a
        # column at all (e.g. a market-cap figure, an externally-known
        # equity balance). Injected as a real literal column so every
        # existing "if col in df.columns" guard downstream (calculate_
        # ratios/calculate_ratios_multi_dataset/calculate_altman_z_score)
        # works completely unchanged - the constant just looks like any
        # other mapped column to them. Applies uniformly to every row,
        # since a fixed value can't vary per row/period.
        constants = kwargs.get('constants', {})
        for concept, value in constants.items():
            if value is None or value == "":
                continue
            const_col = f"__const__{concept}"
            df = df.with_columns(pl.lit(float(value)).alias(const_col))
            mapping = dict(mapping)
            mapping[concept] = const_col

        # 1. Standard Ratios - use multi-dataset if dataset_mapping provided
        if ratios:
            if dataset_mapping and all_datasets:
                # Multi-dataset mode
                df = service.calculate_ratios_multi_dataset(
                    df, mapping, dataset_mapping, all_datasets, ratios
                )
            else:
                # Single dataset mode
                df = service.calculate_ratios(df, mapping, ratios)

        # 2. Altman Z-Score
        if kwargs.get('do_altman_z'):
            df = service.calculate_altman_z_score(
                df, mapping, is_public=kwargs.get('is_public', False)
            )

        # 3. Vertical Analysis
        v_base = kwargs.get('vertical_base')
        v_cols = kwargs.get('vertical_cols', [])
        if v_base and v_cols:
            df = service.calculate_vertical_analysis(df, v_base, v_cols)

        # 4. Horizontal Analysis
        h_period = kwargs.get('horizontal_period')
        h_cols = kwargs.get('horizontal_cols', [])
        if h_period and h_cols:
            df = service.calculate_horizontal_analysis(df, h_period, h_cols)

        return df

    def _melt_statement_to_long(self, df: pl.DataFrame, account_col: str,
                                 value_cols: List[str], period_col: str = None,
                                 account_concept_map: Dict[str, str] = None) -> pl.DataFrame:
        """Normalize a row-based financial statement (accounts as rows,
        one or more value columns) into a long (period, __concept, __val)
        frame - one row per (period, mapped account). Handles all three
        shapes a parsed statement can be in:
        - still wide with one column per period (len(value_cols) > 1) -
          unpivoted into long form
        - already long format (a single value_cols entry + period_col)
        - single-period, single value column (no period_col at all) -
          synthesizes a single "Period 1" label

        Shared by reshape_statement_to_concepts (pivots this into a wide
        table on its own) and build_ratio_base (concatenates several of
        these - one per attached statement - before a single combined
        pivot, so multiple statements' periods align by label instead of
        each statement being reduced to just its first row). Rows not
        present in account_concept_map are dropped (not defaulted to any
        concept), since guessing wrong here would silently corrupt every
        ratio computed from the result. Period labels are always cast to
        string so labels from different statements can be compared.
        """
        account_concept_map = account_concept_map or {}
        if not account_concept_map:
            raise ValueError("account_concept_map is empty - map at least one account to a concept first.")
        if not value_cols:
            raise ValueError("No value column(s) specified.")

        mapped = df.filter(pl.col(account_col).is_in(list(account_concept_map.keys())))
        if mapped.height == 0:
            raise ValueError("None of the mapped account names were found in the data.")

        mapped = mapped.with_columns(
            pl.col(account_col).replace(account_concept_map).alias("__concept")
        )

        if len(value_cols) > 1:
            # Still wide (one column per period) - unpivot so every shape
            # converges on the same long frame.
            long = mapped.unpivot(
                index=["__concept"], on=value_cols,
                variable_name="period", value_name="__val"
            )
        elif period_col:
            long = mapped.select([
                pl.col("__concept"),
                pl.col(period_col).cast(pl.Utf8).alias("period"),
                pl.col(value_cols[0]).alias("__val"),
            ])
        else:
            long = mapped.select([
                pl.col("__concept"),
                pl.lit("Period 1").alias("period"),
                pl.col(value_cols[0]).alias("__val"),
            ])
        return long.select(["period", "__concept", "__val"])

    def reshape_statement_to_concepts(self, df: pl.DataFrame, account_col: str,
                                       value_cols: List[str], period_col: str = None,
                                       account_concept_map: Dict[str, str] = None) -> pl.DataFrame:
        """Bridge from a row-based financial statement (accounts as rows,
        e.g. "Cash", "Total Assets", one or more value columns) to the
        wide, concept-as-column shape financial_ratios()/FinancialService
        need (one row per period, columns named total_assets/revenue/...).

        Multiple account rows mapped to the SAME concept are summed by
        the pivot's aggregate_function - this is what lets a rollup like
        "Total Assets" stand alone (map only that row) or, if a statement
        has no explicit subtotal line, several detail rows be mapped to
        the same concept and summed instead.
        """
        long = self._melt_statement_to_long(df, account_col, value_cols, period_col, account_concept_map)
        return long.pivot(index="period", on="__concept", values="__val", aggregate_function="sum")

    def build_ratio_base(self, name_to_df: Dict[str, pl.DataFrame],
                          statement_specs: Dict[str, dict]) -> Tuple[pl.DataFrame, dict]:
        """Combine one or more per-statement-type sources into ONE wide,
        period-indexed table with concept keys as columns, ready for
        FinancialService.calculate_ratios()/calculate_altman_z_score()/etc.
        with an identity mapping ({concept: concept}).

        This replaces FinancialService.calculate_ratios_multi_dataset's
        cross-dataset expressions, which only ever used the FIRST row of
        each dataset whenever two concepts came from different dataframe
        objects - silently discarding every other period. Aligning by
        period LABEL here (one concat + one summing pivot) is correct for
        any number of periods per statement, not just one.

        name_to_df: every dataset name a spec might reference, INCLUDING
        the primary dataset (e.g. "Current Dataset" -> primary_df) - the
        old dataset_mapping/all_datasets split intentionally excluded the
        primary, which breaks here since a statement in row-mode might be
        the primary dataset itself.
        statement_specs: {stmt_type: spec}, where spec is one of:
          - row-mode:    {"dataset_name", "account_col", "value_cols",
                          "period_col" (optional), "account_concept_map"}
          - column-mode: {"dataset_name", "mapping": {concept: column_name}}
            (column-mode rows are treated as already one-row-per-period,
            in row order - "Period 1", "Period 2", ... - since a plain
            wide table has no explicit period label of its own; this
            matches how a single, no-row-mode dataset was always treated.)

        Returns (base_df, report). report has:
          - "periods": sorted list of period labels present in the result
          - "warnings": list of human-readable strings (e.g. periods
            dropped because they weren't shared by every statement) -
            non-fatal, meant to be shown to the user
        Raises ValueError if the statements share no common period at all,
        or if no statement contributed any usable data.
        """
        long_frames = []
        per_statement_periods = {}

        for stmt_type, spec in statement_specs.items():
            dataset_name = spec.get("dataset_name")
            df = name_to_df.get(dataset_name)
            if df is None:
                raise ValueError(f"Dataset '{dataset_name}' for {stmt_type} was not found.")

            if "account_concept_map" in spec:
                long = self._melt_statement_to_long(
                    df, spec["account_col"], spec["value_cols"],
                    spec.get("period_col"), spec["account_concept_map"]
                )
            else:
                mapping = spec.get("mapping", {})
                valid = {concept: col for concept, col in mapping.items() if col and col in df.columns}
                if not valid or df.height == 0:
                    continue
                period_labels = [f"Period {i + 1}" for i in range(df.height)]
                wide_slice = df.select([pl.col(col).alias(concept) for concept, col in valid.items()])
                wide_slice = wide_slice.with_columns(pl.Series("period", period_labels))
                long = wide_slice.unpivot(
                    index=["period"], on=list(valid.keys()),
                    variable_name="__concept", value_name="__val"
                )

            if long.height == 0:
                continue
            per_statement_periods[stmt_type] = set(long["period"].unique(maintain_order=True).to_list())
            long_frames.append(long)

        if not long_frames:
            raise ValueError("No statement data to combine - map at least one statement's accounts or columns.")

        warnings = []
        period_sets = list(per_statement_periods.values())
        if len(period_sets) > 1:
            common_periods = set.intersection(*period_sets)
            all_periods = set.union(*period_sets)
            if not common_periods:
                details = "; ".join(f"{stmt}: {sorted(periods)}" for stmt, periods in per_statement_periods.items())
                raise ValueError(
                    "No common period across statements - their period labels don't match. "
                    f"Found - {details}. Make sure periods are labeled consistently across statements "
                    "(e.g. all '2023', not a mix of '2023' and 'FY2023')."
                )
            dropped = all_periods - common_periods
            if dropped:
                warnings.append(
                    f"Some periods weren't present in every statement and were excluded: {sorted(dropped)}"
                )
        else:
            common_periods = period_sets[0]

        combined = pl.concat(long_frames, how="vertical")
        if len(period_sets) > 1:
            combined = combined.filter(pl.col("period").is_in(list(common_periods)))

        base_df = combined.pivot(index="period", on="__concept", values="__val", aggregate_function="sum")

        report = {
            "periods": sorted(base_df["period"].unique(maintain_order=True).to_list()),
            "warnings": warnings,
        }
        return base_df, report

    def ifrs9_staging(self, df: pl.DataFrame, mapping: Dict[str, str], thresholds: Dict[str, int]) -> pl.DataFrame:
        """Perform IFRS 9 Staging"""
        from caatmaster.services.ifrs9_service import IFRS9Service
        service = IFRS9Service()
        return service.perform_staging(df, mapping, thresholds)

    def ifrs9_scenario_ecl(self, df: pl.DataFrame, mapping: Dict[str, str], weights: Dict[str, float] = None,
                            variance_threshold_pct: float = 20.0) -> pl.DataFrame:
        """Probability-weighted IFRS 9 ECL across base/upside/downside scenarios"""
        from caatmaster.services.ifrs9_service import IFRS9Service
        service = IFRS9Service()
        return service.calculate_scenario_weighted_ecl(df, mapping, weights, variance_threshold_pct)

    def sox_sod_analysis(self, df: pl.DataFrame, user_col: str, action_col: str, conflicts: List[Dict]) -> pl.DataFrame:
        """Perform SOX SoD Analysis"""
        from caatmaster.services.sox_service import SoxService
        service = SoxService()
        return service.analyze_sod_conflicts(df, user_col, action_col, conflicts)

    def coso_risk_heatmap(self, df: pl.DataFrame, category_col: str, risk_score_col: str, mapping: Dict[str, str]) -> pl.DataFrame:
        """Generate COSO Risk Heatmap"""
        from caatmaster.services.coso_service import CosoService
        service = CosoService()
        return service.generate_risk_heatmap(df, category_col, risk_score_col, mapping)

    def sox_access_review(self, df: pl.DataFrame, status_col: str, terminated_values: List[str] = None,
                           activity_date_col: str = None, termination_date_col: str = None) -> pl.DataFrame:
        """SOX ITGC user access review - flags activity by a terminated/inactive user"""
        from caatmaster.services.sox_service import SoxService
        service = SoxService()
        return service.access_review_analysis(df, status_col, terminated_values, activity_date_col, termination_date_col)

    def ias36_implied_growth_rate(self, df: pl.DataFrame, carrying_value_col: str, discount_rate_col: str,
                                   cash_flow_columns: List[str], benchmark_growth_col: str = None,
                                   benchmark_growth_value: float = None, flag_threshold_pp: float = 2.0) -> pl.DataFrame:
        """IAS 36 reverse-DCF - solves for the implied terminal growth rate per CGU"""
        from caatmaster.services.ias36_service import IAS36Service
        service = IAS36Service()
        return service.calculate_implied_growth_rate(
            df, carrying_value_col, discount_rate_col, cash_flow_columns,
            benchmark_growth_col, benchmark_growth_value, flag_threshold_pp
        )

    def ifrs16_lease_liability(self, df: pl.DataFrame, mapping: Dict[str, str],
                                threshold_bps: float = 50.0) -> pl.DataFrame:
        """IFRS 16 lease liability/ROU asset and IBR reasonableness check"""
        from caatmaster.services.ifrs16_service import IFRS16Service
        service = IFRS16Service()
        return service.calculate_lease_liability(df, mapping, threshold_bps)

    def ifrs15_margin_cusum(self, df: pl.DataFrame, revenue_col: str, cost_col: str, date_col: str,
                             group_col: str = None, k_multiplier: float = 0.5,
                             h_multiplier: float = 4.0) -> pl.DataFrame:
        """IFRS 15 CUSUM margin-shift detection"""
        from caatmaster.services.ifrs15_service import IFRS15Service
        service = IFRS15Service()
        return service.detect_margin_shifts_cusum(df, revenue_col, cost_col, date_col, group_col,
                                                     k_multiplier, h_multiplier)

    def ifrs15_timing_gap(self, df: pl.DataFrame, revenue_date_col: str, delivery_date_col: str,
                           threshold_days: int = 0) -> pl.DataFrame:
        """IFRS 15 revenue recognition timing-gap check"""
        from caatmaster.services.ifrs15_service import IFRS15Service
        service = IFRS15Service()
        return service.detect_revenue_timing_gap(df, revenue_date_col, delivery_date_col, threshold_days)

    def ias37_provision_trend(self, df: pl.DataFrame, mapping: Dict[str, str],
                               change_threshold_pct: float = 30.0) -> pl.DataFrame:
        """IAS 37 YoY provision trend-break check, with optional legal-claims cross-check"""
        from caatmaster.services.ias37_service import IAS37Service
        service = IAS37Service()
        return service.cross_check_legal_claims(df, mapping, change_threshold_pct)

    def ias2_nrv_writedown(self, df: pl.DataFrame, mapping: Dict[str, str],
                            tolerance_pct: float = 0.0) -> pl.DataFrame:
        """IAS 2 inventory net realizable value write-down test"""
        from caatmaster.services.ias2_service import IAS2Service
        service = IAS2Service()
        return service.detect_nrv_writedowns(df, mapping, tolerance_pct)

    def ias21_fx_rate_check(self, df: pl.DataFrame, mapping: Dict[str, str],
                             tolerance_pct: float = 1.0) -> pl.DataFrame:
        """IAS 21 foreign currency rate consistency check"""
        from caatmaster.services.ias21_service import IAS21Service
        service = IAS21Service()
        return service.detect_fx_rate_deviations(df, mapping, tolerance_pct)

    def ias12_dta_recoverability(self, df: pl.DataFrame, mapping: Dict[str, str],
                                  benchmark_profit_col: str = None, benchmark_profit_value: float = None,
                                  flag_threshold_pct: float = 20.0) -> pl.DataFrame:
        """IAS 12 deferred tax asset recoverability check"""
        from caatmaster.services.ias12_service import IAS12Service
        service = IAS12Service()
        return service.calculate_required_taxable_profit(
            df, mapping, benchmark_profit_col, benchmark_profit_value, flag_threshold_pct
        )

    # ============================================================================
    # AUDIT TRANSFORMATION IMPLEMENTATIONS
    # ============================================================================

    def audit_benford_law(self, df: pl.DataFrame, column: str, digits: int = 1,
                           significant_only: bool = False, digit_col: str = "leading_digit",
                           expected_col: str = "benford_expected",
                           deviation_col: str = "benford_deviation") -> pl.DataFrame:
        """Benford's Law analysis — adds the leading digit(s), that digit's
        expected Benford frequency, and how far the ACTUAL frequency in
        this dataset deviates from it. Supports 1- or 2-digit analysis and
        "significant digits only" the same way the dialog's own preview
        chart does, so what you see in Run Analysis matches what gets
        committed to the dataset."""
        import numpy as np

        def leading_digits(value):
            if value is None:
                return None
            try:
                abs_v = abs(float(value))
            except (TypeError, ValueError):
                return None
            if abs_v == 0:
                return None
            if significant_only:
                s = f"{abs_v:.10g}".replace('.', '').lstrip('0')
            else:
                s = str(abs_v)
            # Leading zeros (e.g. from "0.114") are never Benford's "leading
            # digit" — always skip to the first non-zero digit before
            # taking N digits, regardless of significant_only.
            digs_all = [c for c in s if c.isdigit()]
            start = 0
            while start < len(digs_all) and digs_all[start] == '0':
                start += 1
            digs = digs_all[start:]
            if not digs:
                return None
            if digits == 1:
                return digs[0]
            return "".join(digs[:2]) if len(digs) >= 2 else None

        result = df.with_columns(
            pl.col(column).map_elements(leading_digits, return_dtype=pl.Utf8).alias(digit_col)
        )

        if digits == 1:
            expected_map = {str(i): np.log10(1 + 1 / i) * 100 for i in range(1, 10)}
        else:
            expected_map = {f"{d:02d}": np.log10(1 + 1 / d) * 100 for d in range(10, 100)}

        non_null = result[digit_col].drop_nulls()
        total = len(non_null)
        actual_map = {}
        if total:
            for row in non_null.value_counts().to_dicts():
                actual_map[row[digit_col]] = row["count"] / total * 100

        def expected_for(d):
            return expected_map.get(d) if d is not None else None

        def deviation_for(d):
            if d is None:
                return None
            return abs(actual_map.get(d, 0.0) - expected_map.get(d, 0.0))

        return result.with_columns([
            pl.col(digit_col).map_elements(expected_for, return_dtype=pl.Float64).alias(expected_col),
            pl.col(digit_col).map_elements(deviation_for, return_dtype=pl.Float64).alias(deviation_col),
        ])

    # ============================================================================
    # AI TRANSFORMATION IMPLEMENTATIONS
    # ============================================================================

    @staticmethod
    def _require_ai_manager(ai_manager, feature_name: str):
        if ai_manager is None or ai_manager.get_provider() is None:
            raise ValueError(
                f"No AI provider configured. Please configure one in AI Settings before using {feature_name}."
            )

    def ai_explain_column(self, df: pl.DataFrame, column: str, output_col: str,
                          style: str = "concise", ai_manager=None, **kwargs) -> pl.DataFrame:
        """AI-generated plain-English explanation of what each value in
        `column` likely represents, in an audit context. Used to return the
        literal static string f"AI analysis of {column}" regardless of the
        data — not analysis at all. Now makes real batched LLM calls."""
        from caatmaster.services.ai_service import batched_ai_map
        self._require_ai_manager(ai_manager, "AI Explain")

        detail = "one sentence" if style == "concise" else "two to three sentences, with specific reasoning"
        values = df[column].to_list()

        def build_prompt(batch):
            items = "\n".join(f"{i}. {v}" for i, v in enumerate(batch))
            return (
                f"You are helping an auditor understand a dataset column named '{column}'.\n"
                f"For each of the {len(batch)} values below, write a {detail} plain-English "
                f"explanation of what it likely represents or indicates, in an audit context.\n\n{items}\n\n"
                f'Return JSON: {{"results": ["explanation for item 0", "explanation for item 1", ...]}} '
                f"— exactly {len(batch)} strings, same order as the input."
            )

        def parse_response(raw, batch):
            return [str(x) for x in raw]

        results = batched_ai_map(ai_manager, values, build_prompt, parse_response,
                                  task_type="column_generation", fallback="[AI explanation unavailable for this batch]")
        return df.with_columns(pl.Series(name=output_col, values=results))

    def ai_sentiment_analysis(self, df: pl.DataFrame, column: str, output_col: str = None,
                              output_cols: Optional[List[str]] = None, ai_manager=None, **kwargs) -> pl.DataFrame:
        """Real LLM-based sentiment scoring (-1.0 very negative to 1.0 very
        positive), plus a derived Positive/Negative/Neutral label. Used to
        count matches against a 7-word positive / 7-word negative keyword
        list — real text (sarcasm, negation, domain vocabulary like audit
        findings) defeats that trivially.

        The registry declares two output columns ({column}_sentiment_score
        and {column}_sentiment_label), so the pipeline's auto-naming passes
        output_cols=[score_name, label_name]; output_col alone is accepted
        too for direct/manual calls."""
        from caatmaster.services.ai_service import batched_ai_map
        self._require_ai_manager(ai_manager, "AI Sentiment")

        if output_cols and len(output_cols) >= 2:
            score_col, label_col = output_cols[0], output_cols[1]
        else:
            score_col = output_col or f"{column}_sentiment_score"
            label_col = f"{score_col}_label"

        values = df[column].to_list()

        def build_prompt(batch):
            items = "\n".join(f"{i}. {v}" for i, v in enumerate(batch))
            return (
                f"Analyze the sentiment of each of the {len(batch)} texts below, on a scale from "
                f"-1.0 (very negative) to 1.0 (very positive), 0.0 being neutral.\n\n{items}\n\n"
                f'Return JSON: {{"results": [-0.2, 0.8, ...]}} — exactly {len(batch)} numbers, same order.'
            )

        def parse_response(raw, batch):
            return [float(x) for x in raw]

        scores = batched_ai_map(ai_manager, values, build_prompt, parse_response, fallback=0.0)
        labels = ["Positive" if s > 0.15 else "Negative" if s < -0.15 else "Neutral" for s in scores]
        return df.with_columns([
            pl.Series(name=score_col, values=scores, dtype=pl.Float64),
            pl.Series(name=label_col, values=labels),
        ])

    def ai_entity_extraction(self, df: pl.DataFrame, column: str, output_col: str,
                             entity_type: str = 'email', ai_manager=None, **kwargs) -> pl.DataFrame:
        """Real LLM-based entity extraction. Used to be plain regex — fine
        for well-formed data, but real audit text is messy ("call me at
        555.123.4567 x2", "paid $1,200 CAD on the 3rd") in ways a fixed
        pattern misses and an LLM handles natively."""
        from caatmaster.services.ai_service import batched_ai_map
        self._require_ai_manager(ai_manager, "AI Extract")

        entity_label = {
            'email': 'email addresses', 'phone': 'phone numbers',
            'date': 'dates', 'money': 'monetary amounts'
        }.get(entity_type, entity_type)
        values = df[column].to_list()

        def build_prompt(batch):
            items = "\n".join(f"{i}. {v}" for i, v in enumerate(batch))
            return (
                f"Extract all {entity_label} mentioned in each of the {len(batch)} texts below. "
                f"If a text has multiple matches, join them with ', '. If none, use an empty string.\n\n{items}\n\n"
                f'Return JSON: {{"results": ["match1, match2", "", ...]}} — exactly {len(batch)} strings, same order.'
            )

        def parse_response(raw, batch):
            return [str(x) for x in raw]

        results = batched_ai_map(ai_manager, values, build_prompt, parse_response, fallback="")
        return df.with_columns(pl.Series(name=output_col, values=results))

    def ai_pattern_learning(self, df: pl.DataFrame, column: str, output_col: str,
                            pattern: str = None, ai_manager=None, **kwargs) -> pl.DataFrame:
        """AI-powered Flash Fill: derive a new value from each row of
        `column` per a described pattern/instruction (e.g. "extract just
        the last name", "convert to YYYY-MM-DD", "keep only the numeric
        part"). Used to literally copy the source column unchanged — a
        100% no-op with no data-derived behavior at all."""
        from caatmaster.services.ai_service import batched_ai_map
        self._require_ai_manager(ai_manager, "AI Pattern Learning")

        instruction = pattern or (
            "Infer the most likely useful derived/cleaned-up version of each value "
            "(e.g. normalize formatting, extract the most meaningful part) based on "
            "the patterns visible across the values as a whole."
        )
        values = df[column].to_list()

        def build_prompt(batch):
            items = "\n".join(f"{i}. {v}" for i, v in enumerate(batch))
            return (
                f"Apply this transformation instruction to each of the {len(batch)} values below: "
                f'"{instruction}"\n\n{items}\n\n'
                f'Return JSON: {{"results": ["transformed value 0", "transformed value 1", ...]}} '
                f"— exactly {len(batch)} strings, same order as the input."
            )

        def parse_response(raw, batch):
            return [str(x) for x in raw]

        results = batched_ai_map(ai_manager, values, build_prompt, parse_response,
                                  task_type="column_generation", fallback=None)
        return df.with_columns(pl.Series(name=output_col, values=results))

    # ============================================================================
    # ML CLASSIFICATION & PREDICTION IMPLEMENTATIONS
    # ============================================================================

    def ml_classify(self, df: pl.DataFrame, features: List[str], target: str, output_col: str, probability_col: str,
                   model_id: str = None, metrics_sink: Optional[dict] = None, **kwargs) -> pl.DataFrame:
        """ML Classification - trains model and predicts (simplified)"""
        try:
            from sklearn.ensemble import RandomForestClassifier
            from sklearn.preprocessing import LabelEncoder
            import numpy as np
        except ImportError:
            # Fallback: return mock predictions
            return df.with_columns([
                pl.lit("unknown").alias(output_col),
                pl.lit(0.5).alias(probability_col)
            ])

        # Prepare features
        X = df.select(features).to_pandas()
        y_raw = df[target].to_pandas()

        # Encode target if string
        le = LabelEncoder()
        y = le.fit_transform(y_raw.astype(str))

        # Train simple model
        model = RandomForestClassifier(n_estimators=50, random_state=42)
        model.fit(X, y)

        # Predict
        predictions = model.predict(X)
        probabilities = model.predict_proba(X).max(axis=1)

        # Map back to original labels
        predicted_labels = le.inverse_transform(predictions)

        self._capture_tree_model_metrics(metrics_sink, "Classification (Random Forest)", True,
                                          y_raw.astype(str), predicted_labels, le, features, model, X=X)
        if metrics_sink is not None:
            metrics_sink['mean_confidence'] = float(probabilities.mean())

        return df.with_columns([
            pl.Series(name=output_col, values=predicted_labels),
            pl.Series(name=probability_col, values=probabilities)
        ])

    def ml_risk_score(self, df: pl.DataFrame, group_column: str, features: List[str], output_col: str,
                      metrics_sink: Optional[dict] = None, **kwargs) -> pl.DataFrame:
        """Calculate risk score per group"""
        import numpy as np

        # Normalize features
        feature_data = df.select(features).to_numpy()
        means = np.mean(feature_data, axis=0)
        stds = np.std(feature_data, axis=0)
        stds[stds == 0] = 1
        normalized = (feature_data - means) / stds

        # Calculate risk as weighted sum of normalized features (simplified)
        weights = np.ones(len(features)) / len(features)
        risk_scores = np.dot(normalized, weights)
        risk_scores = (risk_scores - risk_scores.min()) / (risk_scores.max() - risk_scores.min() + 1e-8)

        if metrics_sink is not None:
            metrics_sink['model_type'] = 'Risk Score (equal-weighted)'
            metrics_sink['feature_weights'] = {f: float(w) for f, w in zip(features, weights)}
            metrics_sink['min_score'] = float(risk_scores.min())
            metrics_sink['max_score'] = float(risk_scores.max())
            metrics_sink['mean_score'] = float(risk_scores.mean())
            top_n = min(10, len(risk_scores))
            top_idx = np.argsort(risk_scores)[::-1][:top_n]
            metrics_sink['top_risk_row_indices'] = [int(i) for i in top_idx]
            metrics_sink['top_risk_scores'] = [float(risk_scores[i]) for i in top_idx]

        return df.with_columns(pl.Series(name=output_col, values=risk_scores))

    def ml_predict(self, df: pl.DataFrame, model_id: str, features: List[str], output_col: str,
                   metrics_sink: Optional[dict] = None, **kwargs) -> pl.DataFrame:
        """Apply trained model to predict new values"""
        import joblib
        from pathlib import Path

        # Try to load model
        from caatmaster.paths import models_dir
        model_path = models_dir() / f"{model_id}.joblib"

        if not model_path.exists():
            if metrics_sink is not None:
                metrics_sink['model_id'] = model_id
                metrics_sink['model_found'] = False
            # Fallback: return original values with mock prediction
            return df.with_columns(pl.col(features[0]).alias(output_col))

        try:
            model = joblib.load(model_path)
            X = df.select(features).to_pandas()
            predictions = model.predict(X)
            if metrics_sink is not None:
                import numpy as np
                metrics_sink['model_id'] = model_id
                metrics_sink['model_found'] = True
                metrics_sink['model_path'] = str(model_path)
                metrics_sink['rows_predicted'] = int(len(predictions))
                preds_arr = np.asarray(predictions)
                if preds_arr.dtype.kind in 'iuf':
                    metrics_sink['prediction_mean'] = float(preds_arr.mean())
                    metrics_sink['prediction_min'] = float(preds_arr.min())
                    metrics_sink['prediction_max'] = float(preds_arr.max())
                else:
                    from collections import Counter
                    metrics_sink['prediction_value_counts'] = dict(Counter(preds_arr.tolist()))
            return df.with_columns(pl.Series(name=output_col, values=predictions))
        except Exception:
            if metrics_sink is not None:
                metrics_sink['model_id'] = model_id
                metrics_sink['model_found'] = True
                metrics_sink['error'] = 'Prediction failed; used fallback passthrough.'
            return df.with_columns(pl.col(features[0]).alias(output_col))

    # ============================================================================
    # AI ENRICHMENT IMPLEMENTATIONS
    # ============================================================================

    def ai_classify(self, df: pl.DataFrame, column: str, categories: List[str], output_col: str,
                   confidence_col: str, ai_manager=None, **kwargs) -> pl.DataFrame:
        """Real LLM-based text classification with a confidence score. Used
        to be keyword-substring matching against the category names
        themselves — meaning it could only ever "classify" text that
        literally contained the category word."""
        from caatmaster.services.ai_service import batched_ai_map
        self._require_ai_manager(ai_manager, "AI Text Classification")

        cats = categories or ["Unclassified"]
        values = df[column].to_list()

        def build_prompt(batch):
            items = "\n".join(f"{i}. {v}" for i, v in enumerate(batch))
            cat_list = ", ".join(f'"{c}"' for c in cats)
            return (
                f"Classify each of the {len(batch)} texts below into exactly one of these categories: "
                f"{cat_list}.\n\n{items}\n\n"
                f'Return JSON: {{"results": [{{"category": "...", "confidence": 0.0-1.0}}, ...]}} '
                f"— exactly {len(batch)} objects, same order as the input, category must be one of the given options."
            )

        def parse_response(raw, batch):
            return [(str(r.get("category", cats[0])), float(r.get("confidence", 0.5))) for r in raw]

        results = batched_ai_map(ai_manager, values, build_prompt, parse_response, fallback=(cats[0], 0.0))
        return df.with_columns([
            pl.Series(name=output_col, values=[r[0] for r in results]),
            pl.Series(name=confidence_col, values=[r[1] for r in results], dtype=pl.Float64)
        ])

    def ai_summarize(self, df: pl.DataFrame, column: str, max_length: int, output_col: str,
                     ai_manager=None, **kwargs) -> pl.DataFrame:
        """Real LLM summarization. Used to just truncate the text and add
        "..." — truncation is not summarization, it discards whatever was
        past the cutoff instead of condensing the whole thing."""
        from caatmaster.services.ai_service import batched_ai_map
        self._require_ai_manager(ai_manager, "AI Summarize")

        values = df[column].to_list()

        def build_prompt(batch):
            items = "\n".join(f"{i}. {v}" for i, v in enumerate(batch))
            return (
                f"Summarize each of the {len(batch)} texts below in no more than {max_length} characters each. "
                f"Preserve the most important facts/figures.\n\n{items}\n\n"
                f'Return JSON: {{"results": ["summary 0", "summary 1", ...]}} — exactly {len(batch)} strings, same order.'
            )

        def parse_response(raw, batch):
            return [str(x)[:max_length] for x in raw]

        results = batched_ai_map(ai_manager, values, build_prompt, parse_response,
                                  task_type="column_generation", fallback="")
        return df.with_columns(pl.Series(name=output_col, values=results))

    def ai_enrich(self, df: pl.DataFrame, column: str, enrichment_type: str, output_col: str,
                 ai_manager=None, **kwargs) -> pl.DataFrame:
        """Real LLM-based enrichment. Used to be a 5-keyword industry
        lookup table, a hardcoded "Neutral" for sentiment (never actually
        computed), and a first-word split for category — none of which
        looked at the value's actual meaning."""
        from caatmaster.services.ai_service import batched_ai_map
        self._require_ai_manager(ai_manager, "AI Enrich")

        instructions = {
            "industry": "Identify the most likely industry this value relates to (e.g. Technology, Healthcare, Financial, Retail, Manufacturing, Other).",
            "sentiment": "Classify the sentiment as exactly one of: Positive, Negative, Neutral.",
            "category": "Assign the single most fitting short category label for this value.",
            "entity": "Extract the primary named entity (person, organization, or place) mentioned, or an empty string if none.",
        }
        instruction = instructions.get(enrichment_type, f"Enrich this value according to: {enrichment_type}")
        values = df[column].to_list()

        def build_prompt(batch):
            items = "\n".join(f"{i}. {v}" for i, v in enumerate(batch))
            return (
                f"For each of the {len(batch)} values below: {instruction}\n\n{items}\n\n"
                f'Return JSON: {{"results": ["answer 0", "answer 1", ...]}} — exactly {len(batch)} short strings, same order.'
            )

        def parse_response(raw, batch):
            return [str(x) for x in raw]

        results = batched_ai_map(ai_manager, values, build_prompt, parse_response, fallback="")
        return df.with_columns(pl.Series(name=output_col, values=results))

    def ai_generate_column(self, df: pl.DataFrame, column_name: str, instruction: str,
                           generated_code: str, **kwargs) -> pl.DataFrame:
        """Execute AI-generated column code, sandboxed via
        services.ai_service.safe_exec_polars_code. A bare
        exec_globals={"pl": pl} is not a sandbox on its own: Python
        auto-injects the real __builtins__ into any globals dict that
        doesn't define its own, giving generated code access to
        __import__/open/eval/etc. unless __builtins__ is explicitly
        restricted."""
        from caatmaster.services.ai_service import safe_exec_polars_code
        try:
            return safe_exec_polars_code(generated_code, df)
        except Exception as e:
            print(f"Error executing AI-generated column code: {e}")
            raise

    # ============================================================================
    # SUPERVISED LEARNING - REGRESSION
    # ============================================================================

    @staticmethod
    def _capture_regression_metrics(metrics_sink: Optional[dict], model_type: str,
                                     y_true, y_pred, feature_names: List[str],
                                     coefficients: Optional[List[float]] = None,
                                     intercept: Optional[float] = None):
        """Fill an optional metrics_sink dict with the regression metrics an
        AnalysisReport builder needs — computed here, at the one point where
        the fitted model/predictions actually exist, since none of this
        survives once the method returns just a prediction column."""
        if metrics_sink is None:
            return
        import numpy as np
        from sklearn.metrics import r2_score, mean_squared_error, mean_absolute_error
        y_true_arr = np.asarray(y_true, dtype=float)
        y_pred_arr = np.asarray(y_pred, dtype=float)
        metrics_sink['model_type'] = model_type
        metrics_sink['task'] = 'regression'
        metrics_sink['r_squared'] = float(r2_score(y_true_arr, y_pred_arr))
        mse = float(mean_squared_error(y_true_arr, y_pred_arr))
        metrics_sink['mse'] = mse
        metrics_sink['rmse'] = mse ** 0.5
        metrics_sink['mae'] = float(mean_absolute_error(y_true_arr, y_pred_arr))
        # MAPE is undefined wherever y_true is 0 — skip those points rather
        # than let sklearn's mean_absolute_percentage_error blow up to a
        # meaningless huge number from a single zero actual.
        nonzero = y_true_arr != 0
        if nonzero.any():
            mape = float(np.mean(np.abs((y_true_arr[nonzero] - y_pred_arr[nonzero]) / y_true_arr[nonzero])) * 100)
            metrics_sink['mape'] = mape
            if not nonzero.all():
                metrics_sink['mape_excluded_zero_actuals'] = int((~nonzero).sum())
        if coefficients is not None:
            metrics_sink['coefficients'] = dict(zip(feature_names, [float(c) for c in coefficients]))
        if intercept is not None:
            metrics_sink['intercept'] = float(intercept)

    @staticmethod
    def _capture_classification_metrics(metrics_sink: Optional[dict], model_type: str,
                                         y_true, y_pred, classes: List[str],
                                         y_proba=None, proba_classes: List = None):
        """Fill an optional metrics_sink dict with classification metrics:
        accuracy, confusion matrix, F1/precision/recall (both macro- and
        weighted-averaged, since which is "right" depends on whether class
        imbalance should count against the model), and AUC when per-class
        probabilities are available (binary: standard ROC AUC; multi-class:
        macro-averaged one-vs-rest, sklearn's standard extension)."""
        if metrics_sink is None:
            return
        from sklearn.metrics import (
            accuracy_score, confusion_matrix, f1_score, precision_score, recall_score
        )
        metrics_sink['model_type'] = model_type
        metrics_sink['task'] = 'classification'
        metrics_sink['accuracy'] = float(accuracy_score(y_true, y_pred))
        metrics_sink['classes'] = [str(c) for c in classes]
        metrics_sink['confusion_matrix'] = confusion_matrix(y_true, y_pred, labels=classes).tolist()
        for avg in ('macro', 'weighted'):
            metrics_sink[f'f1_{avg}'] = float(f1_score(y_true, y_pred, labels=classes, average=avg, zero_division=0))
            metrics_sink[f'precision_{avg}'] = float(precision_score(y_true, y_pred, labels=classes, average=avg, zero_division=0))
            metrics_sink[f'recall_{avg}'] = float(recall_score(y_true, y_pred, labels=classes, average=avg, zero_division=0))

        if y_proba is not None:
            try:
                from sklearn.metrics import roc_auc_score
                if len(classes) == 2:
                    # Column for the "positive" (second, per proba_classes order) class.
                    pos_idx = 1
                    if proba_classes is not None:
                        pos_idx = list(proba_classes).index(classes[1]) if classes[1] in list(proba_classes) else 1
                    metrics_sink['auc'] = float(roc_auc_score(y_true, y_proba[:, pos_idx]))
                else:
                    metrics_sink['auc_macro_ovr'] = float(
                        roc_auc_score(y_true, y_proba, multi_class='ovr', average='macro', labels=classes)
                    )
            except Exception:
                pass  # AUC is a bonus metric — never let it block the rest of the report

    @staticmethod
    def _capture_feature_importance(metrics_sink: Optional[dict], feature_names: List[str], importances) -> None:
        if metrics_sink is None or importances is None:
            return
        metrics_sink['feature_importances'] = dict(zip(feature_names, [float(v) for v in importances]))

    def ml_linear_regression(self, df: pl.DataFrame, features: List[str], target: str,
                             output_col: str = "y_hat", fit_intercept: bool = True,
                             metrics_sink: Optional[dict] = None, **kwargs) -> pl.DataFrame:
        """Linear regression prediction"""
        try:
            from sklearn.linear_model import LinearRegression
            from sklearn.preprocessing import StandardScaler

            # Convert to pandas for sklearn
            X = df.select(features).to_pandas()
            y = df[target].to_pandas()

            # Scale features
            scaler = StandardScaler()
            X_scaled = scaler.fit_transform(X)

            # Train model
            model = LinearRegression(fit_intercept=fit_intercept)
            model.fit(X_scaled, y)

            # Predict
            y_pred = model.predict(X_scaled)

            self._capture_regression_metrics(metrics_sink, "Linear Regression", y, y_pred, features,
                                              coefficients=model.coef_, intercept=model.intercept_)

            return df.with_columns(pl.Series(name=output_col, values=y_pred))

        except Exception as e:
            print(f"Linear regression error: {e}")
            raise

    def ml_glm(self, df: pl.DataFrame, features: List[str], target: str,
               output_col: str = "y_hat", family: str = "gaussian",
               metrics_sink: Optional[dict] = None, **kwargs) -> pl.DataFrame:
        """Generalized Linear Model prediction"""
        try:
            import statsmodels.api as sm
            from statsmodels.genmod.families import Gaussian, Binomial, Poisson, Gamma

            family_map = {
                "gaussian": Gaussian(),
                "binomial": Binomial(),
                "poisson": Poisson(),
                "gamma": Gamma()
            }

            # Convert to pandas for statsmodels
            X = df.select(features).to_pandas()
            y = df[target].to_pandas()

            # Add constant for intercept
            X = sm.add_constant(X)

            # Fit GLM
            model = sm.GLM(y, X, family=family_map.get(family, Gaussian()))
            result = model.fit()

            # Predict
            y_pred = result.predict(X)

            if metrics_sink is not None:
                self._capture_regression_metrics(metrics_sink, f"GLM ({family})", y, y_pred, features,
                                                  coefficients=[result.params[f] for f in features],
                                                  intercept=result.params.get('const'))
                metrics_sink['pseudo_r_squared'] = float(1 - result.deviance / result.null_deviance) \
                    if result.null_deviance else None
                metrics_sink['p_values'] = {f: float(result.pvalues[f]) for f in features}

            return df.with_columns(pl.Series(name=output_col, values=y_pred))

        except Exception as e:
            print(f"GLM error: {e}")
            raise

    # ============================================================================
    # SUPERVISED LEARNING - TREE-BASED
    # ============================================================================

    def _capture_tree_model_metrics(self, metrics_sink: Optional[dict], model_type: str,
                                     is_classification: bool, y, y_pred, le, features: List[str], model,
                                     X=None):
        """Shared metrics capture for the 5 tree-based methods below, which
        all share the same is_classification branch + feature_importances_
        API. y/y_pred should be the DECODED (original label space) values
        for classification, or the encoder-scale values for regression
        (matching whatever the model was actually fit/evaluated against).
        X (the feature matrix used to fit), if given, is used to compute
        predict_proba for AUC — every sklearn/xgboost/lightgbm classifier
        used here supports it."""
        if metrics_sink is None:
            return
        self._capture_feature_importance(metrics_sink, features, getattr(model, 'feature_importances_', None))
        if is_classification:
            y_proba, proba_classes = None, None
            if X is not None and hasattr(model, 'predict_proba'):
                y_proba = model.predict_proba(X)
                proba_classes = le.inverse_transform(model.classes_)
            self._capture_classification_metrics(metrics_sink, model_type, y, y_pred, list(le.classes_),
                                                  y_proba=y_proba, proba_classes=proba_classes)
        else:
            self._capture_regression_metrics(metrics_sink, model_type, y, y_pred, features)

    def ml_decision_tree(self, df: pl.DataFrame, features: List[str], target: str,
                         output_col: str = "prediction", max_depth: int = 10,
                         min_samples_split: int = 2, min_samples_leaf: int = 1,
                         metrics_sink: Optional[dict] = None, **kwargs) -> pl.DataFrame:
        """Decision tree prediction"""
        try:
            from sklearn.tree import DecisionTreeClassifier, DecisionTreeRegressor
            from sklearn.preprocessing import LabelEncoder

            # Convert to pandas
            X = df.select(features).to_pandas()
            y = df[target].to_pandas()

            # Encode target if categorical
            le = LabelEncoder()
            y_encoded = le.fit_transform(y)

            # Determine if classification or regression
            is_classification = len(le.classes_) <= 10 and y.dtype == 'object'

            # Train model
            if is_classification:
                model = DecisionTreeClassifier(max_depth=max_depth, min_samples_split=min_samples_split, min_samples_leaf=min_samples_leaf)
            else:
                model = DecisionTreeRegressor(max_depth=max_depth, min_samples_split=min_samples_split, min_samples_leaf=min_samples_leaf)

            model.fit(X, y_encoded)

            # Predict
            y_pred = model.predict(X)

            # Decode if classification
            if is_classification:
                y_pred = le.inverse_transform(y_pred.astype(int))
                self._capture_tree_model_metrics(metrics_sink, "Decision Tree", True, y, y_pred, le, features, model, X=X)
            else:
                self._capture_tree_model_metrics(metrics_sink, "Decision Tree", False, y_encoded, y_pred, le, features, model)

            return df.with_columns(pl.Series(name=output_col, values=y_pred))

        except Exception as e:
            print(f"Decision tree error: {e}")
            raise

    def ml_random_forest(self, df: pl.DataFrame, features: List[str], target: str,
                         output_col: str = "prediction", n_estimators: int = 100,
                         max_depth: int = 10, min_samples_split: int = 2,
                         min_samples_leaf: int = 1, metrics_sink: Optional[dict] = None,
                         **kwargs) -> pl.DataFrame:
        """Random forest prediction"""
        try:
            from sklearn.ensemble import RandomForestClassifier, RandomForestRegressor
            from sklearn.preprocessing import LabelEncoder

            X = df.select(features).to_pandas()
            y = df[target].to_pandas()

            le = LabelEncoder()
            y_encoded = le.fit_transform(y)

            is_classification = len(le.classes_) <= 10 and y.dtype == 'object'

            if is_classification:
                model = RandomForestClassifier(n_estimators=n_estimators, max_depth=max_depth,
                                               min_samples_split=min_samples_split, min_samples_leaf=min_samples_leaf)
            else:
                model = RandomForestRegressor(n_estimators=n_estimators, max_depth=max_depth,
                                              min_samples_split=min_samples_split, min_samples_leaf=min_samples_leaf)

            model.fit(X, y_encoded)
            y_pred = model.predict(X)

            if is_classification:
                y_pred = le.inverse_transform(y_pred.astype(int))
                self._capture_tree_model_metrics(metrics_sink, "Random Forest", True, y, y_pred, le, features, model, X=X)
            else:
                self._capture_tree_model_metrics(metrics_sink, "Random Forest", False, y_encoded, y_pred, le, features, model)

            return df.with_columns(pl.Series(name=output_col, values=y_pred))

        except Exception as e:
            print(f"Random forest error: {e}")
            raise

    def ml_gradient_boosting(self, df: pl.DataFrame, features: List[str], target: str,
                             output_col: str = "prediction", n_estimators: int = 100,
                             learning_rate: float = 0.1, max_depth: int = 5,
                             min_samples_split: int = 2, min_samples_leaf: int = 1,
                             metrics_sink: Optional[dict] = None, **kwargs) -> pl.DataFrame:
        """Gradient boosting prediction"""
        try:
            from sklearn.ensemble import GradientBoostingClassifier, GradientBoostingRegressor
            from sklearn.preprocessing import LabelEncoder

            # Validate parameters
            learning_rate = max(0.01, float(learning_rate))
            n_estimators = max(1, int(n_estimators))
            max_depth = max(1, int(max_depth))
            min_samples_split = max(2, int(min_samples_split))
            min_samples_leaf = max(1, int(min_samples_leaf))

            X = df.select(features).to_pandas()
            y = df[target].to_pandas()

            le = LabelEncoder()
            y_encoded = le.fit_transform(y)

            is_classification = len(le.classes_) <= 10 and y.dtype == 'object'

            if is_classification:
                model = GradientBoostingClassifier(n_estimators=n_estimators, learning_rate=learning_rate,
                                                   max_depth=max_depth, min_samples_split=min_samples_split,
                                                   min_samples_leaf=min_samples_leaf)
            else:
                model = GradientBoostingRegressor(n_estimators=n_estimators, learning_rate=learning_rate,
                                                  max_depth=max_depth, min_samples_split=min_samples_split,
                                                  min_samples_leaf=min_samples_leaf)

            model.fit(X, y_encoded)
            y_pred = model.predict(X)

            if is_classification:
                y_pred = le.inverse_transform(y_pred.astype(int))
                self._capture_tree_model_metrics(metrics_sink, "Gradient Boosting", True, y, y_pred, le, features, model, X=X)
            else:
                self._capture_tree_model_metrics(metrics_sink, "Gradient Boosting", False, y_encoded, y_pred, le, features, model)

            return df.with_columns(pl.Series(name=output_col, values=y_pred))

        except Exception as e:
            print(f"Gradient boosting error: {e}")
            raise

    def ml_xgboost(self, df: pl.DataFrame, features: List[str], target: str,
                   output_col: str = "prediction", n_estimators: int = 100,
                   learning_rate: float = 0.1, max_depth: int = 6,
                   subsample: float = 0.8, colsample_bytree: float = 0.8,
                   metrics_sink: Optional[dict] = None, **kwargs) -> pl.DataFrame:
        """XGBoost prediction"""
        try:
            import xgboost as xgb
            from sklearn.preprocessing import LabelEncoder

            # Validate parameters
            learning_rate = max(0.01, float(learning_rate))
            n_estimators = max(1, int(n_estimators))
            max_depth = max(1, int(max_depth))
            subsample = max(0.1, min(1.0, float(subsample)))
            colsample_bytree = max(0.1, min(1.0, float(colsample_bytree)))

            X = df.select(features).to_pandas()
            y = df[target].to_pandas()

            le = LabelEncoder()
            y_encoded = le.fit_transform(y)

            is_classification = len(le.classes_) <= 10 and y.dtype == 'object'

            if is_classification:
                model = xgb.XGBClassifier(n_estimators=n_estimators, learning_rate=learning_rate,
                                          max_depth=max_depth, subsample=subsample,
                                          colsample_bytree=colsample_bytree, use_label_encoder=False,
                                          eval_metric='logloss')
            else:
                model = xgb.XGBRegressor(n_estimators=n_estimators, learning_rate=learning_rate,
                                         max_depth=max_depth, subsample=subsample,
                                         colsample_bytree=colsample_bytree)

            model.fit(X, y_encoded)
            y_pred = model.predict(X)

            if is_classification:
                y_pred = le.inverse_transform(y_pred.astype(int))
                self._capture_tree_model_metrics(metrics_sink, "XGBoost", True, y, y_pred, le, features, model, X=X)
            else:
                self._capture_tree_model_metrics(metrics_sink, "XGBoost", False, y_encoded, y_pred, le, features, model)

            return df.with_columns(pl.Series(name=output_col, values=y_pred))

        except ImportError:
            raise ImportError("xgboost not installed. Install with: pip install xgboost")
        except Exception as e:
            print(f"XGBoost error: {e}")
            raise

    def ml_lightgbm(self, df: pl.DataFrame, features: List[str], target: str,
                    output_col: str = "prediction", n_estimators: int = 100,
                    learning_rate: float = 0.1, num_leaves: int = 31,
                    min_child_samples: int = 20, metrics_sink: Optional[dict] = None,
                    **kwargs) -> pl.DataFrame:
        """LightGBM prediction"""
        try:
            import lightgbm as lgb
            from sklearn.preprocessing import LabelEncoder

            # Validate parameters
            learning_rate = max(0.01, float(learning_rate))
            n_estimators = max(1, int(n_estimators))
            num_leaves = max(2, min(200, int(num_leaves)))
            min_child_samples = max(1, int(min_child_samples))

            X = df.select(features).to_pandas()
            y = df[target].to_pandas()

            le = LabelEncoder()
            y_encoded = le.fit_transform(y)

            is_classification = len(le.classes_) <= 10 and y.dtype == 'object'

            if is_classification:
                model = lgb.LGBMClassifier(n_estimators=n_estimators, learning_rate=learning_rate,
                                           num_leaves=num_leaves, min_child_samples=min_child_samples,
                                           verbose=-1)
            else:
                model = lgb.LGBMRegressor(n_estimators=n_estimators, learning_rate=learning_rate,
                                          num_leaves=num_leaves, min_child_samples=min_child_samples,
                                          verbose=-1)

            model.fit(X, y_encoded)
            y_pred = model.predict(X)

            if is_classification:
                y_pred = le.inverse_transform(y_pred.astype(int))
                self._capture_tree_model_metrics(metrics_sink, "LightGBM", True, y, y_pred, le, features, model, X=X)
            else:
                self._capture_tree_model_metrics(metrics_sink, "LightGBM", False, y_encoded, y_pred, le, features, model)

            return df.with_columns(pl.Series(name=output_col, values=y_pred))

        except ImportError:
            raise ImportError("lightgbm not installed. Install with: pip install lightgbm")
        except Exception as e:
            print(f"LightGBM error: {e}")
            raise

    # ============================================================================
    # UNSUPERVISED LEARNING - CLUSTERING
    # ============================================================================

    def _capture_clustering_metrics(self, metrics_sink: Optional[dict], model_type: str,
                                     X_original, labels, feature_names: List[str],
                                     inertia: Optional[float] = None):
        """Cluster sizes + per-cluster feature means (in the ORIGINAL,
        unscaled units — far more interpretable than standardized-scale
        centers) + inertia/silhouette where computable."""
        if metrics_sink is None:
            return
        import numpy as np
        from collections import Counter

        metrics_sink['model_type'] = model_type
        labels_arr = np.asarray(labels)
        size_counts = Counter(labels_arr.tolist())
        metrics_sink['n_clusters'] = len([lbl for lbl in size_counts if lbl != -1])
        metrics_sink['cluster_sizes'] = {str(k): int(v) for k, v in sorted(size_counts.items())}
        if -1 in size_counts:
            metrics_sink['n_noise'] = int(size_counts[-1])

        X_arr = X_original.to_numpy() if hasattr(X_original, 'to_numpy') else np.asarray(X_original)
        centers = {}
        for lbl in sorted(size_counts.keys()):
            if lbl == -1:
                continue
            mask = labels_arr == lbl
            centers[str(lbl)] = {f: float(v) for f, v in zip(feature_names, X_arr[mask].mean(axis=0))}
        metrics_sink['cluster_centers'] = centers

        if inertia is not None:
            metrics_sink['inertia'] = float(inertia)

        n_real_clusters = metrics_sink['n_clusters']
        if 2 <= n_real_clusters < len(labels_arr):
            try:
                from sklearn.metrics import silhouette_score, davies_bouldin_score
                metrics_sink['silhouette_score'] = float(silhouette_score(X_arr, labels_arr))
                # Davies-Bouldin: lower is better (unlike silhouette, where
                # higher is better) — average similarity between each
                # cluster and its most-similar other cluster.
                metrics_sink['davies_bouldin_score'] = float(davies_bouldin_score(X_arr, labels_arr))
            except Exception:
                pass

    def ml_cluster(self, df: pl.DataFrame, columns: List[str],
                    n_clusters: int = 3, output_col: str = "cluster",
                    metrics_sink: Optional[dict] = None, **kwargs) -> pl.DataFrame:
        """K-Means clustering across one or more feature columns."""
        try:
            from sklearn.cluster import KMeans
            from sklearn.preprocessing import StandardScaler

            X = df.select(columns).to_pandas()

            scaler = StandardScaler()
            X_scaled = scaler.fit_transform(X)

            model = KMeans(n_clusters=n_clusters, random_state=42, n_init=10)
            labels = model.fit_predict(X_scaled)

            self._capture_clustering_metrics(metrics_sink, "K-Means", X, labels, columns,
                                              inertia=model.inertia_)

            return df.with_columns(pl.Series(name=output_col, values=labels))

        except Exception as e:
            print(f"K-Means error: {e}")
            raise

    def ml_dbscan(self, df: pl.DataFrame, features: List[str],
                  output_col: str = "cluster", eps: float = 0.5,
                  min_samples: int = 5, metrics_sink: Optional[dict] = None,
                  **kwargs) -> pl.DataFrame:
        """DBSCAN clustering"""
        try:
            from sklearn.cluster import DBSCAN
            from sklearn.preprocessing import StandardScaler

            X = df.select(features).to_pandas()

            # Scale features
            scaler = StandardScaler()
            X_scaled = scaler.fit_transform(X)

            # Fit DBSCAN
            model = DBSCAN(eps=eps, min_samples=min_samples)
            labels = model.fit_predict(X_scaled)

            self._capture_clustering_metrics(metrics_sink, "DBSCAN", X, labels, features)

            return df.with_columns(pl.Series(name=output_col, values=labels))

        except Exception as e:
            print(f"DBSCAN error: {e}")
            raise

    def ml_gmm(self, df: pl.DataFrame, features: List[str],
               output_col: str = "cluster", n_components: int = 3,
               metrics_sink: Optional[dict] = None, **kwargs) -> pl.DataFrame:
        """Gaussian Mixture Model clustering"""
        try:
            from sklearn.mixture import GaussianMixture
            from sklearn.preprocessing import StandardScaler

            X = df.select(features).to_pandas()

            # Scale features
            scaler = StandardScaler()
            X_scaled = scaler.fit_transform(X)

            # Fit GMM
            model = GaussianMixture(n_components=n_components)
            labels = model.fit_predict(X_scaled)

            self._capture_clustering_metrics(metrics_sink, "Gaussian Mixture", X, labels, features)

            return df.with_columns(pl.Series(name=output_col, values=labels))

        except Exception as e:
            print(f"GMM error: {e}")
            raise

    # ============================================================================
    # TIME SERIES FORECASTING
    # ============================================================================

    @staticmethod
    def _capture_forecast_metrics(metrics_sink: Optional[dict], model_type: str,
                                   actual, fitted, forecast_values=None, model_params: Optional[dict] = None):
        """Fill an optional metrics_sink dict with forecast quality metrics.
        There's no ground truth for the actual forecast period (it's the
        future), so what's reported is the standard proxy: in-sample fit
        quality (RMSE/MAE/MAPE between the model's fitted values and the
        historical actuals it was fit on), plus a summary of the forecast
        itself (how many periods, its range)."""
        if metrics_sink is None:
            return
        import numpy as np
        actual_arr = np.asarray(actual, dtype=float)
        fitted_arr = np.asarray(fitted, dtype=float)
        metrics_sink['model_type'] = model_type
        metrics_sink['task'] = 'forecasting'

        # Some models (e.g. ARIMA with differencing) leave the first few
        # periods' fitted values as NaN — exclude those from fit metrics.
        mask = ~(np.isnan(actual_arr) | np.isnan(fitted_arr))
        if mask.any():
            errors = actual_arr[mask] - fitted_arr[mask]
            metrics_sink['in_sample_rmse'] = float(np.sqrt(np.mean(errors ** 2)))
            metrics_sink['in_sample_mae'] = float(np.mean(np.abs(errors)))
            nonzero = actual_arr[mask] != 0
            if nonzero.any():
                metrics_sink['in_sample_mape'] = float(
                    np.mean(np.abs(errors[nonzero] / actual_arr[mask][nonzero])) * 100
                )
            metrics_sink['in_sample_points'] = int(mask.sum())

        if forecast_values is not None:
            fc = np.asarray(forecast_values, dtype=float)
            metrics_sink['forecast_periods'] = int(len(fc))
            metrics_sink['forecast_mean'] = float(fc.mean())
            metrics_sink['forecast_min'] = float(fc.min())
            metrics_sink['forecast_max'] = float(fc.max())

        if model_params:
            metrics_sink['model_params'] = model_params

    def ml_arima(self, df: pl.DataFrame, column: str, output_col: str = "forecast",
                 order_p: int = 1, order_d: int = 1, order_q: int = 1,
                 steps: int = 12, metrics_sink: Optional[dict] = None, **kwargs) -> pl.DataFrame:
        """ARIMA time series forecasting - extends dataset with forecast values"""
        try:
            from statsmodels.tsa.arima.model import ARIMA
            import numpy as np

            # Get the time series data - convert to float64
            series = df[column].to_pandas().astype(np.float64)
            n = len(series)

            # Fit ARIMA model
            model = ARIMA(series, order=(order_p, order_d, order_q))
            result = model.fit()

            # Forecast future values
            forecast = result.forecast(steps=steps)

            self._capture_forecast_metrics(
                metrics_sink, f"ARIMA({order_p},{order_d},{order_q})",
                series.values, result.fittedvalues.values, forecast_values=forecast.values,
                model_params={'order': f'({order_p},{order_d},{order_q})', 'aic': float(result.aic)}
            )

            # Step 1: Add forecast column to original df with NaN values (Float64 type)
            result_df = df.with_columns(pl.lit(np.nan).cast(pl.Float64).alias(output_col))

            # Step 2: Create new rows for forecast period
            new_rows = []
            for val in forecast.values:
                row = {col: None for col in df.columns}
                row[column] = None  # Original value is null for new rows
                row[output_col] = float(val)
                new_rows.append(row)

            # Step 3: Concatenate original df with new rows
            if new_rows:
                new_df = pl.DataFrame(new_rows)
                # Ensure output_col is Float64
                if output_col in new_df.columns:
                    new_df = new_df.with_columns(pl.col(output_col).cast(pl.Float64))
                result_df = pl.concat([result_df, new_df], how="vertical")

            return result_df

        except Exception as e:
            print(f"ARIMA error: {e}")
            raise

    def ml_ets(self, df: pl.DataFrame, column: str, output_col: str = "forecast",
               trend: str = "add", seasonal: str = None, steps: int = 12,
               metrics_sink: Optional[dict] = None, **kwargs) -> pl.DataFrame:
        """Exponential Smoothing - extends dataset with forecast values"""
        try:
            from statsmodels.tsa.holtwinters import ExponentialSmoothing
            import numpy as np

            # Get the time series data - convert to float64
            series = df[column].to_pandas().astype(np.float64)
            n = len(series)

            # Determine seasonal periods (if any)
            seasonal_periods = None
            if seasonal:
                seasonal_periods = 12  # Monthly data assumption

            # Fit ETS model
            model = ExponentialSmoothing(
                series,
                trend=trend if trend else None,
                seasonal=seasonal,
                seasonal_periods=seasonal_periods
            )
            result = model.fit()

            # Forecast future values
            forecast = result.forecast(steps=steps)

            self._capture_forecast_metrics(
                metrics_sink, f"ETS (trend={trend}, seasonal={seasonal})",
                series.values, result.fittedvalues.values, forecast_values=forecast.values,
                model_params={'trend': trend, 'seasonal': seasonal, 'aic': float(result.aic)}
            )

            # Step 1: Add forecast column to original df with NaN values (Float64 type)
            result_df = df.with_columns(pl.lit(np.nan).cast(pl.Float64).alias(output_col))

            # Step 2: Create new rows for forecast period
            new_rows = []
            for val in forecast.values:
                row = {col: None for col in df.columns}
                row[column] = None
                row[output_col] = float(val)
                new_rows.append(row)

            # Step 3: Concatenate original df with new rows
            if new_rows:
                new_df = pl.DataFrame(new_rows)
                # Ensure output_col is Float64
                if output_col in new_df.columns:
                    new_df = new_df.with_columns(pl.col(output_col).cast(pl.Float64))
                result_df = pl.concat([result_df, new_df], how="vertical")

            return result_df

        except Exception as e:
            print(f"ETS error: {e}")
            raise

    # ============================================================================
    # AUDIT IMPLEMENTATIONS
    # ============================================================================

    def audit_duplicate_detection(self, df: pl.DataFrame, columns: List[str], output_col: str,
                                  flag_col: str, **kwargs) -> pl.DataFrame:
        """Detect duplicate rows based on one or more columns.

        Works for both paradigms — a single column (do THIS column's values
        repeat elsewhere?) and multiple columns (does the full combination
        repeat elsewhere?) — since both are just "group by columns, count
        occurrences of each group."

        Grouping uses a struct key (pl.struct) rather than a delimited
        string concatenation, so that distinct column combinations cannot
        collide into the same key (e.g. ("A_B", "C") and ("A", "B_C")
        joined with "_" both produce "A_B_C"). A struct compares each
        field independently regardless of what characters the data
        contains.
        """
        key_expr = pl.struct(columns)
        return df.with_columns([
            key_expr.rank(method="dense").cast(pl.Int64).sub(1).alias(output_col),
            (pl.len().over(columns) > 1).alias(flag_col),
        ])

    def audit_gap_analysis(self, df: pl.DataFrame, id_column: str, output_col: str = "is_missing_sequence",
                           missing_count_col: str = "gaps_after_this", metrics_sink: Dict[str, Any] = None,
                           new_range_after: Optional[int] = 1000, **kwargs) -> pl.DataFrame:
        """Gaps in a numbering sequence (invoices, cheques, journal entries).

        Numbers may carry a prefix ("INV-01033", "CHQ/2026/0007"): the
        trailing digits are the sequence and the text before them names the
        series, so each prefix is checked on its own. Rows come back in
        their original order; the row just before each gap is flagged with
        how many numbers are missing after it. The missing ranges are
        listed in the step's metrics. IDs with no trailing number can't be
        sequenced and are left unflagged (and counted). A jump of more than
        new_range_after numbers (a separate range such as JV-90000 after
        JV-03202) is listed as a new range, not as thousands of missing
        numbers; 0 or None reports every jump as a gap."""
        s = df[id_column]
        work = df.select(pl.int_range(pl.len()).alias("_row"))
        if s.dtype.is_integer():
            work = work.with_columns(pl.lit("").alias("_prefix"), s.cast(pl.Int64).alias("_num"))
        elif s.dtype.is_float():
            work = work.with_columns(pl.lit("").alias("_prefix"), s.cast(pl.Int64, strict=False).alias("_num"))
        else:
            txt = s.cast(pl.Utf8).str.strip_chars()
            work = work.with_columns(
                txt.str.extract(r"^(.*?)(\d+)$", 1).alias("_prefix"),
                txt.str.extract(r"^(.*?)(\d+)$", 2).cast(pl.Int64, strict=False).alias("_num"),
            )
        seq = (work.filter(pl.col("_num").is_not_null())
               .sort(["_prefix", "_num", "_row"])
               .with_columns(pl.col("_num").shift(-1).over("_prefix").alias("_next"))
               .with_columns(((pl.col("_next") - pl.col("_num") - 1).clip(lower_bound=0).fill_null(0)).alias("_gap")))
        # A duplicated number appears twice; only its last copy may carry the gap.
        seq = seq.with_columns(pl.when(pl.col("_next") == pl.col("_num")).then(0).otherwise(pl.col("_gap")).alias("_gap"))
        limit = int(new_range_after) if new_range_after not in (None, "") else 0
        breaks = seq.filter(pl.col("_gap") > limit) if limit > 0 else seq.head(0)
        if limit > 0:
            seq = seq.with_columns(pl.when(pl.col("_gap") > limit).then(0).otherwise(pl.col("_gap")).alias("_gap"))
        gaps = work.join(seq.select("_row", "_gap"), on="_row", how="left").sort("_row")["_gap"]
        if metrics_sink is not None:
            ranges = (seq.filter(pl.col("_gap") > 0)
                      .select("_prefix", (pl.col("_num") + 1).alias("from"), (pl.col("_next") - 1).alias("to"), "_gap"))
            metrics_sink["gaps"] = {
                "missing_numbers": int(ranges["_gap"].sum() or 0),
                "ranges": [{"prefix": r["_prefix"], "from": r["from"], "to": r["to"], "count": r["_gap"]}
                           for r in ranges.head(200).to_dicts()],
                "unsequenced_ids": int(work["_num"].null_count() - s.null_count()),
                "series": int(seq["_prefix"].n_unique()) if seq.height else 0,
                "new_ranges": [{"prefix": r["_prefix"], "after": r["_num"], "starts_at": r["_next"]}
                               for r in breaks.head(50).to_dicts()],
            }
        return df.with_columns(
            (gaps.fill_null(0) > 0).alias(output_col),
            gaps.cast(pl.Int64).alias(missing_count_col),
        )

    def tb_integrity_check(self, df: pl.DataFrame, balance_column: str = None, debit_column: str = None,
                           credit_column: str = None, prior_balance_column: str = None,
                           account_column: str = None, tolerance: float = 0.5,
                           retained_earnings_accounts: List[str] = None, profit_and_loss_prefixes: List[str] = None,
                           dividend_accounts: List[str] = None,
                           metrics_sink: Dict[str, Any] = None) -> pl.DataFrame:
        """Trial balance integrity: the balances net to zero (current and,
        if given, prior year), within a rounding tolerance; every account
        has a code; no account code appears twice. Row-level problems are
        flagged in tb_account_issue_flag; the whole-balance checks are
        reported as checks, which become findings when they fail."""
        if balance_column:
            cy = pl.col(balance_column).cast(pl.Float64, strict=False).fill_null(0)
        elif debit_column and credit_column:
            cy = (pl.col(debit_column).cast(pl.Float64, strict=False).fill_null(0)
                  - pl.col(credit_column).cast(pl.Float64, strict=False).fill_null(0))
        else:
            raise ValueError("Trial balance check: give a signed balance column, or debit and credit columns")
        checks = []
        net = float(df.select(cy.sum()).item() or 0.0)
        checks.append({"name": "Trial balance nets to zero (current year)", "passed": bool(abs(net) <= tolerance),
                       "detail": f"nets to {net:,.2f}" + ("" if abs(net) <= tolerance else f"; tolerance {tolerance:,.2f}")})
        if prior_balance_column:
            pnet = float(df.select(pl.col(prior_balance_column).cast(pl.Float64, strict=False).fill_null(0).sum()).item() or 0.0)
            checks.append({"name": "Trial balance nets to zero (prior year)", "passed": bool(abs(pnet) <= tolerance),
                           "detail": f"nets to {pnet:,.2f}"})
        issue = pl.lit(False)
        reason = pl.lit(None, dtype=pl.Utf8)
        if account_column:
            acct = pl.col(account_column).cast(pl.Utf8).str.strip_chars()
            missing = blank_expr(pl.col(account_column))
            dup = acct.is_duplicated() & ~missing
            issue = missing | dup
            reason = (pl.when(missing).then(pl.lit("no account code"))
                      .when(dup).then(pl.lit("account code appears more than once")).otherwise(None))
            n_missing = int(df.select(missing.sum()).item())
            n_dup = int(df.select(dup.sum()).item())
            checks.append({"name": "Every account has a code", "passed": bool(n_missing == 0), "detail": f"{n_missing:,} without a code"})
            checks.append({"name": "No account code repeated", "passed": bool(n_dup == 0), "detail": f"{n_dup:,} rows share a code"})
        if retained_earnings_accounts:
            # Roll-forward: this year's (pre-close) retained earnings equal last
            # year's retained earnings plus last year's result and dividends,
            # i.e. the prior-year balances of all of those accounts summed.
            if not (account_column and prior_balance_column):
                raise ValueError("Trial balance check: the retained earnings roll-forward needs the account code "
                                 "and prior-year balance columns")
            if not profit_and_loss_prefixes:
                raise ValueError("Trial balance check: the roll-forward needs the codes profit and loss accounts start with")
            acct = pl.col(account_column).cast(pl.Utf8).str.strip_chars()
            re_set = [str(a).strip() for a in retained_earnings_accounts]
            divs = [str(a).strip() for a in (dividend_accounts or [])]
            is_pl = pl.any_horizontal([acct.str.starts_with(str(p).strip()) for p in profit_and_loss_prefixes])
            is_re = acct.is_in(re_set)
            py = pl.col(prior_balance_column).cast(pl.Float64, strict=False).fill_null(0)
            found = df.filter(is_re)
            if found.height == 0:
                raise ValueError(f"Trial balance check: retained earnings account(s) {', '.join(re_set)} aren't in the trial balance")
            cy_re = float(df.select(cy.filter(is_re).sum()).item() or 0.0)
            expected = float(df.select(py.filter(is_re | is_pl | acct.is_in(divs)).sum()).item() or 0.0)
            diff = cy_re - expected
            checks.append({"name": "Retained earnings roll forward from the prior year",
                           "passed": bool(abs(diff) <= tolerance),
                           "detail": f"opening {-cy_re:,.2f} vs prior year closing plus result{' and dividends' if divs else ''} "
                                     f"{-expected:,.2f} (credit shown positive); difference {-diff:,.2f}"})
        if metrics_sink is not None:
            metrics_sink["checks"] = checks
            metrics_sink["tb_net"] = net
        return df.with_columns(issue.alias("tb_account_issue_flag"), reason.alias("tb_account_issue"))

    def audit_sequence_check(self, df: pl.DataFrame, column: str, ascending: bool = True,
                            output_col: str = None) -> pl.DataFrame:
        """Flags each row whose value breaks strict ascending (or
        descending) order relative to the row directly before it, in the
        table's ACTUAL current row order - not sorted first, unlike gap
        analysis. A check or invoice
        number issued out of chronological order is a classic fraud/error
        indicator that a gap check alone won't catch (nothing is missing,
        it's just out of order)."""
        output_col = output_col or f"{column}_out_of_sequence"
        values = df[column].to_list()

        flags = [False] * len(values)
        for i in range(1, len(values)):
            prev, curr = values[i - 1], values[i]
            if prev is None or curr is None:
                continue
            flags[i] = (curr < prev) if ascending else (curr > prev)

        return df.with_columns(pl.Series(name=output_col, values=flags))

    def audit_outlier_detection(self, df: pl.DataFrame, column: str, method: str, output_col: str,
                               deviation_col: str, **kwargs) -> pl.DataFrame:
        """Detect statistical outliers for audit"""
        col_data = df[column].to_numpy()
        is_outlier = np.zeros(len(col_data), dtype=bool)
        deviation = np.zeros(len(col_data))

        if method == "zscore" or method == "mad":
            mean = np.mean(col_data)
            std = np.std(col_data)
            if std == 0:
                std = 1
            zscores = np.abs((col_data - mean) / std)
            deviation = zscores
            is_outlier = zscores > 3.0
        else:  # IQR method
            Q1 = np.percentile(col_data, 25)
            Q3 = np.percentile(col_data, 75)
            IQR = Q3 - Q1
            lower = Q1 - 1.5 * IQR
            upper = Q3 + 1.5 * IQR
            is_outlier = (col_data < lower) | (col_data > upper)
            deviation = np.where(col_data < lower, lower - col_data, col_data - upper)
            deviation = np.clip(deviation, 0, None)

        return df.with_columns([
            pl.Series(name=output_col, values=is_outlier),
            pl.Series(name=deviation_col, values=deviation)
        ])

    def audit_round_numbers(self, df: pl.DataFrame, column: str, threshold: float, output_col: str,
                           score_col: str, **kwargs) -> pl.DataFrame:
        """Detect unusually round numbers (potential manipulation).

        roundness = what fraction of the number's digits are trailing
        zeros (e.g. 5000 -> 3 of 4 digits -> 0.75; 150 -> 1 of 3 -> 0.333;
        123.45, having a fractional part at all, -> 0.0). A prior version
        of this scored how close the number's mantissa (its leading
        digits normalized into [1, 10)) was to exactly 1.0 - which is
        mathematically incapable of ever recognizing 200, 500, or 5000 as
        round (their mantissas are 2, 5, and 5 - nowhere near 1), while
        scoring 123.45 as MORE round than 200 purely because 123.45's
        mantissa (1.235) happens to be numerically closer to 1.0. Verified
        against exactly that case while restoring test coverage for this
        method (its own test had been silently skipping itself on any
        exception, which is how this went unnoticed)."""
        def calc_roundness(val):
            if val is None or val == 0:
                return 0.0
            val = abs(float(val))
            if val != int(val):
                return 0.0  # a genuine fractional amount is never "round"
            digit_str = str(int(val))
            trailing_zeros = len(digit_str) - len(digit_str.rstrip('0'))
            return float(trailing_zeros) / len(digit_str)

        roundness = [calc_roundness(v) for v in df[column]]
        is_round = [s >= threshold for s in roundness]

        return df.with_columns([
            pl.Series(name=output_col, values=is_round),
            pl.Series(name=score_col, values=roundness)
        ])

    # ============================================================================
    # STATISTICS ADD GROUP IMPLEMENTATIONS
    # ============================================================================

    def field_statistics(self, df: pl.DataFrame, columns: List[str] = None) -> pl.DataFrame:
        """Comprehensive per-field statistics report, one row per column.
        Numeric columns get the
        full descriptive set (min/max/range/sum/mean/median/mode/std/
        variance/skewness/kurtosis/percentiles/coefficient of variation);
        every column (numeric or not) gets count/missing/unique/most-and-
        least-frequent value. quick_stats() above only ever added 4 values
        as duplicated columns onto the original data - this is a real
        summary table instead, one row per field."""
        import numpy as np
        from scipy import stats as scipy_stats

        columns = columns or df.columns
        n_total = len(df)
        rows = []

        for col in columns:
            s = df[col]
            dtype = s.dtype
            missing = s.null_count()
            non_null = s.drop_nulls()
            is_numeric = dtype.is_numeric()

            row = {
                "column": col, "dtype": str(dtype), "count": n_total,
                "missing": missing,
                "missing_pct": round(missing / n_total * 100, 2) if n_total else 0.0,
                "unique": s.n_unique(),
                "min": None, "max": None, "range": None, "sum": None,
                "mean": None, "median": None, "std": None, "variance": None,
                "skewness": None, "kurtosis": None,
                "p5": None, "p25": None, "p50": None, "p75": None, "p95": None,
                "coefficient_of_variation": None,
                "most_frequent_value": None, "most_frequent_count": None,
                "least_frequent_value": None, "least_frequent_count": None,
            }

            if is_numeric and len(non_null) > 0:
                arr = non_null.to_numpy().astype(float)
                mean = float(np.mean(arr))
                std = float(np.std(arr, ddof=1)) if len(arr) > 1 else 0.0
                row.update({
                    "min": float(np.min(arr)), "max": float(np.max(arr)),
                    "range": float(np.max(arr) - np.min(arr)), "sum": float(np.sum(arr)),
                    "mean": mean, "median": float(np.median(arr)),
                    "std": std, "variance": float(np.var(arr, ddof=1)) if len(arr) > 1 else 0.0,
                    "skewness": float(scipy_stats.skew(arr)) if len(arr) > 2 else None,
                    "kurtosis": float(scipy_stats.kurtosis(arr)) if len(arr) > 3 else None,
                    "p5": float(np.percentile(arr, 5)), "p25": float(np.percentile(arr, 25)),
                    "p50": float(np.percentile(arr, 50)), "p75": float(np.percentile(arr, 75)),
                    "p95": float(np.percentile(arr, 95)),
                    "coefficient_of_variation": (std / mean) if mean != 0 and len(arr) > 1 else None,
                })

            if len(non_null) > 0:
                vc = non_null.value_counts().sort("count", descending=True)
                row["most_frequent_value"] = str(vc[col][0])
                row["most_frequent_count"] = int(vc["count"][0])
                vc_least = vc.sort("count")
                row["least_frequent_value"] = str(vc_least[col][0])
                row["least_frequent_count"] = int(vc_least["count"][0])

            rows.append(row)

        return pl.DataFrame(rows)

    def quick_stats(self, df: pl.DataFrame, column: str, output_cols: List[str] = None) -> pl.DataFrame:
        """Add the column's min/max/mean/std as new columns (same value on every row).
        mean/std are undefined for non-numeric dtypes (polars raises on
        Series.std() for strings), so those two are left null there; min/max
        still work since they're well-defined lexicographically."""
        if output_cols is None or len(output_cols) < 4:
            output_cols = [f"{column}_min", f"{column}_max", f"{column}_mean", f"{column}_std"]
        min_col, max_col, mean_col, std_col = output_cols[:4]
        s = df[column]
        is_numeric = s.dtype.is_numeric()
        return df.with_columns([
            pl.lit(s.min()).alias(min_col),
            pl.lit(s.max()).alias(max_col),
            pl.lit(s.mean() if is_numeric else None).alias(mean_col),
            pl.lit(s.std() if is_numeric else None).alias(std_col),
        ])

    def stat_add_group_stats(self, df: pl.DataFrame, group_column: str, target_column: str,
                            calculations: List[str] = None, **kwargs) -> pl.DataFrame:
        """Add aggregate statistics as columns per group — only the ones
        actually requested via `calculations` (mean/std/min/max/sum/count/
        zscore), rather than always adding all six regardless of what was
        asked for."""
        requested = set(calculations) if calculations else {'mean', 'std'}

        needs_mean = 'mean' in requested or 'zscore' in requested
        needs_std = 'std' in requested or 'zscore' in requested

        agg_exprs = []
        if needs_mean:
            agg_exprs.append(pl.col(target_column).mean().alias(f"{target_column}_mean"))
        if needs_std:
            agg_exprs.append(pl.col(target_column).std().alias(f"{target_column}_std"))
        if 'min' in requested:
            agg_exprs.append(pl.col(target_column).min().alias(f"{target_column}_min"))
        if 'max' in requested:
            agg_exprs.append(pl.col(target_column).max().alias(f"{target_column}_max"))
        if 'sum' in requested:
            agg_exprs.append(pl.col(target_column).sum().alias(f"{target_column}_sum"))
        if 'count' in requested:
            agg_exprs.append(pl.col(target_column).count().alias(f"{target_column}_count"))

        group_stats = df.group_by(group_column, maintain_order=True).agg(agg_exprs) if agg_exprs else df.select(group_column).unique(maintain_order=True)
        result_df = df.join(group_stats, on=group_column, how="left")

        if 'zscore' in requested:
            std_col = pl.col(f"{target_column}_std")
            safe_std = pl.when(std_col == 0).then(1.0).otherwise(std_col)
            result_df = result_df.with_columns(
                ((pl.col(target_column) - pl.col(f"{target_column}_mean")) / safe_std).alias(f"{target_column}_zscore")
            )

        # mean/std may have been computed only as inputs to zscore, not
        # because the caller actually asked to see them as columns.
        drop_cols = [c for c, requested_directly in (
            (f"{target_column}_mean", 'mean' in requested),
            (f"{target_column}_std", 'std' in requested),
        ) if not requested_directly and c in result_df.columns]
        if drop_cols:
            result_df = result_df.drop(drop_cols)

        return result_df

    # ============================================================================
    # COLUMN OPERATION IMPLEMENTATIONS
    # ============================================================================

    def rename_col(self, df: pl.DataFrame, column: str, new_name: str) -> pl.DataFrame:
        """Rename column"""
        return df.rename({column: new_name})

    def duplicate_column(self, df: pl.DataFrame, column: str, new_name: str = None) -> pl.DataFrame:
        """Duplicate column"""
        target = new_name or f"{column}_copy"
        return df.with_columns(pl.col(column).alias(target))

    def delete_column(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Delete column"""
        return df.drop(column)

    # ============================================================================
    # SPLIT OPERATION IMPLEMENTATIONS
    # ============================================================================

    def split_column(self, df: pl.DataFrame, column: str, output_cols: List[str], delimiter: str = ',') -> pl.DataFrame:
        """Split column by delimiter"""
        return df.with_columns(
            pl.col(column).str.split(delimiter).list.to_struct(
                fields=output_cols
            )
        ).unnest(column)

    @staticmethod
    def _resolve_delimiter(delimiter: str, custom_delimiter: str = None) -> str:
        """Map a delimiter option name to its actual character(s), shared
        by every split operation so the option list stays consistent."""
        delimiter_map = {
            'space': ' ',
            'comma': ',',
            'tab': '\t',
            'period': '.',
            'asterisk': '*',
            'pipe': '|',
            'semicolon': ';',
        }
        actual_delimiter = delimiter_map.get(delimiter, delimiter)
        if delimiter == 'custom' and custom_delimiter:
            actual_delimiter = custom_delimiter
        return actual_delimiter

    def split_columns_by_delimiter(self, df: pl.DataFrame, column: str, delimiter: str = ' ', custom_delimiter: str = None, max_splits: int = -1, output_prefix: str = None) -> pl.DataFrame:
        """Split column by delimiter into multiple columns"""
        actual_delimiter = self._resolve_delimiter(delimiter, custom_delimiter)

        # str.split/str.splitn require a String column - a numeric column
        # (e.g. splitting "609.98" on "." to separate whole/decimal parts,
        # or an ID column stored as an int) would otherwise raise a
        # SchemaError before any splitting happens at all.
        if df[column].dtype != pl.Utf8:
            df = df.with_columns(pl.col(column).cast(pl.Utf8))

        # Use provided prefix or default to column name
        prefix = output_prefix or f"{column}_"

        if max_splits > 0:
            # str.splitn returns a Struct (field_0, field_1, ...), not a
            # List - it already null-pads rows with fewer parts than
            # max_splits + 1, so no separate out-of-bounds handling is
            # needed here.
            result = df.with_columns(
                pl.col(column).str.splitn(actual_delimiter, max_splits + 1).alias("_split_parts")
            )
            num_cols = max_splits + 1
            for i in range(num_cols):
                col_name = f"{column}_{i+1}"
                result = result.with_columns(
                    pl.col("_split_parts").struct.field(f"field_{i}").alias(col_name)
                )
            return result.drop("_split_parts")

        # str.split returns a List, whose length varies per row when the
        # delimiter count isn't uniform across the column.
        result = df.with_columns(
            pl.col(column).str.split(actual_delimiter).alias("_split_parts")
        )

        # Determine number of output columns from the TRUE max across the
        # whole column, not a sample of the first few rows - a sample-based
        # estimate silently truncated any row further down that had more
        # delimiters than every sampled row, and worse, list.get(i) used to
        # raise "get index is out of bounds" for rows shorter than i+1 even
        # inside a when/otherwise guard (polars evaluates .then() eagerly
        # across the whole column before masking) - that crashed the whole
        # operation the moment num_cols was set too low.
        actual_max_parts = result.select(pl.col("_split_parts").list.len().max()).item() or 0
        num_cols = min(max(actual_max_parts, 2), 10)  # Between 2 and 10 columns

        # null_on_oob=True returns null for rows with fewer parts than i+1,
        # instead of raising - the actual fix for non-uniform delimiter counts.
        for i in range(num_cols):
            col_name = f"{column}_{i+1}"
            result = result.with_columns(
                pl.col("_split_parts").list.get(i, null_on_oob=True).alias(col_name)
            )

        return result.drop("_split_parts")

    def split_into_rows(self, df: pl.DataFrame, columns: List[str], delimiter: str = 'pipe', custom_delimiter: str = None) -> pl.DataFrame:
        """
        Split delimiter-separated values in one or more aligned columns into
        separate rows — the reverse of cramming multiple line items into one
        cell (e.g. one order row with a pipe-separated "Category" column and
        a pipe-separated "Amount" column, where position i in one pairs with
        position i in the other). Every listed column is split by the same
        delimiter and exploded together, so a row with N delimited values
        becomes N rows, with every other column's value repeated across
        them. A row where none of the columns contain the delimiter is left
        as a single row (a length-1 list explodes to itself).

        Raises if any row ends up with a different item count across the
        selected columns after splitting — that means the columns weren't
        actually aligned, and exploding them anyway would silently pair the
        wrong category with the wrong amount instead of erroring.
        """
        if not columns:
            raise ValueError("Select at least one column to split into rows.")
        for col in columns:
            if col not in df.columns:
                raise ValueError(f"Column '{col}' not found.")

        actual_delimiter = self._resolve_delimiter(delimiter, custom_delimiter)

        result = df
        for col in columns:
            if result[col].dtype != pl.Utf8:
                result = result.with_columns(pl.col(col).cast(pl.Utf8))
            result = result.with_columns(pl.col(col).str.split(actual_delimiter))

        try:
            return result.explode(columns)
        except pl.exceptions.ShapeError:
            raise ValueError(
                f"Columns {columns} don't have matching '{actual_delimiter}'-separated item counts in every "
                f"row — check that the delimiter consistently separates the same number of values across all "
                f"the selected columns before splitting into rows."
            )

    def custom_column_from_math(self, df: pl.DataFrame, expression: str, output_col: str = "custom_result", columns: List[str] = None) -> pl.DataFrame:
        """Create custom column using mathematical expression. `columns` is
        not read here - it exists in the parameter schema so the dialog
        can offer a column picker and so a step's dependencies are
        recorded for lineage, independent of this method's own logic."""
        try:
            result_expr = eval(_resolve_col_shorthand(expression))
            return df.with_columns(result_expr.alias(output_col))
        except Exception as e:
            raise ValueError(f"Invalid expression: {e}")

    def calculated_columns(self, df: pl.DataFrame, formula: str, output_col: str, formula_type: str = "arithmetic") -> pl.DataFrame:
        """Create calculated column using formula"""
        try:
            return df.with_columns(eval(_resolve_col_shorthand(formula)).alias(output_col))
        except Exception as e:
            raise ValueError(f"Invalid formula: {e}")

    def choose_columns(self, df: pl.DataFrame, action: str, columns_to_keep: List[str] = None, columns_to_remove: List[str] = None, column_order: List[str] = None) -> pl.DataFrame:
        """Select, remove, or reorder columns"""
        if action == "keep":
            if columns_to_keep:
                return df.select(columns_to_keep)
        elif action == "remove":
            if columns_to_remove:
                return df.drop(columns_to_remove)
        elif action == "reorder":
            if column_order:
                return df.select(column_order)
        return df

    def add_index_column(self, df: pl.DataFrame, output_col: str = "index", start: int = 0) -> pl.DataFrame:
        """Add a sequential row-number column."""
        return df.with_row_index(name=output_col, offset=start)

    def change_data_type_extended(self, df: pl.DataFrame, column: str, new_dtype: str, format_string: str = None,
                                   on_error: str = "coerce") -> pl.DataFrame:
        """Change column data type with extended type support.

        on_error controls what happens to values that can't convert:
        "coerce" (default) turns them into null so the rest of the column
        still converts — matches how a real messy dataset with a handful
        of "???"/"-" placeholders usually needs to be handled: don't fail
        the whole step over one bad cell. "raise" restores strict
        validation for when you specifically want to be stopped by any
        value that doesn't fit the target type."""
        dtype_map = {
            "Int8": pl.Int8, "Int16": pl.Int16, "Int32": pl.Int32, "Int64": pl.Int64,
            "Float32": pl.Float32, "Float64": pl.Float64,
            "Utf8": pl.Utf8, "Boolean": pl.Boolean,
            "Date": pl.Date, "Datetime": pl.Datetime, "Categorical": pl.Categorical
        }
        target_type = dtype_map.get(new_dtype)
        if not target_type:
            raise ValueError(f"Unsupported data type: {new_dtype}")

        strict = (on_error == "raise")

        if new_dtype in ["Date", "Datetime"] and format_string:
            return df.with_columns(
                pl.col(column).str.to_date(format_string, strict=strict) if new_dtype == "Date"
                else pl.col(column).str.to_datetime(format_string, strict=strict)
            )

        numeric_targets = {"Int8", "Int16", "Int32", "Int64", "Float32", "Float64"}
        if new_dtype in numeric_targets and not df[column].dtype.is_numeric():
            # A plain cast() only understands a bare numeric string - a
            # column of "1,234,567" or "(800,000)" (thousands separators,
            # accounting-negative parentheses) fails every value under a
            # strict cast, or silently turns every one of them into null
            # under coerce, which is how a "Total Assets" column typed as
            # text ends up entirely null (and every ratio built from it
            # wrong) with no visible error anywhere. Clean it to a real
            # number first, then cast to the requested numeric subtype.
            from caatmaster.core.numeric_parsing import clean_numeric_string_expr
            df = df.with_columns(clean_numeric_string_expr(column))

        return df.with_columns(pl.col(column).cast(target_type, strict=strict))

    def rename_columns_bulk(self, df: pl.DataFrame, renames: List[dict] = None, prefix: str = None, suffix: str = None, lowercase: bool = False, uppercase: bool = False) -> pl.DataFrame:
        """Bulk rename columns"""
        result_df = df.clone()

        # Apply individual renames
        if renames:
            rename_map = {r["old_name"]: r["new_name"] for r in renames}
            result_df = result_df.rename(rename_map)

        # Apply prefix/suffix
        if prefix or suffix:
            new_cols = {}
            for col in result_df.columns:
                new_name = ""
                if prefix:
                    new_name += prefix
                new_name += col
                if suffix:
                    new_name += suffix
                new_cols[col] = new_name
            result_df = result_df.rename(new_cols)

        # Apply case conversion
        if lowercase:
            new_cols = {col: col.lower() for col in result_df.columns}
            result_df = result_df.rename(new_cols)
        elif uppercase:
            new_cols = {col: col.upper() for col in result_df.columns}
            result_df = result_df.rename(new_cols)

        return result_df

    def split_alphanumeric(self, df: pl.DataFrame, column: str, output_text: str = None, output_number: str = None) -> pl.DataFrame:
        """Split alphanumeric values into text and numeric parts"""
        output_text = output_text or f"{column}_text"
        output_number = output_number or f"{column}_number"

        return df.with_columns(
            pl.col(column).str.extract(r"^([a-zA-Z\s]*)", group_index=1).alias(output_text),
            pl.col(column).str.extract(r"(\d+\.?\d*)$", group_index=1).alias(output_number)
        )

    def transpose_table(self, df: pl.DataFrame, columns_to_transpose: List[str], include_index: bool = True, index_column: str = "index") -> pl.DataFrame:
        """Transpose rows to columns"""
        if include_index:
            return df.select(columns_to_transpose).transpose(
                include_header=True,
                header_name=index_column
            )
        return df.select(columns_to_transpose).transpose(include_header=False)

    def promote_row_as_header(self, df: pl.DataFrame, row_index: int = 0) -> pl.DataFrame:
        """
        Promote a specific row to become the column headers.

        Args:
            df: Input DataFrame
            row_index: The 0-based index of the row to use as headers

        Returns:
            DataFrame with the specified row as column names
        """
        if row_index >= len(df):
            raise ValueError(f"Row index {row_index} is out of range (dataframe has {len(df)} rows)")

        # Get the row to use as header
        row = df.row(row_index)
        new_headers = []
        seen = {}
        for i, h in enumerate(row):
            h_str = str(h).strip() if h is not None else f"col_{i}"
            # Handle duplicates by appending a suffix
            if h_str in seen:
                seen[h_str] += 1
                h_str = f"{h_str}_{seen[h_str]}"
            else:
                seen[h_str] = 0
            new_headers.append(h_str)

        # Remove the header row and return with new column names
        return df[row_index+1:].rename(dict(zip(df.columns, new_headers)))

    def demote_header_to_row(self, df: pl.DataFrame) -> pl.DataFrame:
        """
        Reverse of promote_row_as_header: turn the current column names into
        the first row of data, and reset columns to generic positional names
        (column_1, column_2, ...). Every column is cast to string first,
        since a header label has to fit into every column regardless of
        that column's original dtype.
        """
        old_headers = [str(c) for c in df.columns]
        new_names = [f"column_{i + 1}" for i in range(len(old_headers))]

        header_row = pl.DataFrame([old_headers], schema=new_names, orient="row")
        str_df = df.select([pl.col(c).cast(pl.Utf8) for c in df.columns])
        str_df.columns = new_names

        return pl.concat([header_row, str_df], how="vertical")

    def remove_rows(self, df: pl.DataFrame, row_indices: List[int], remove: bool = True) -> pl.DataFrame:
        """
        Remove or keep specific rows by index.

        Args:
            df: Input DataFrame
            row_indices: List of row indices to remove or keep
            remove: If True, remove the specified rows. If False, keep only the specified rows.

        Returns:
            DataFrame with rows removed or filtered
        """
        if not row_indices:
            return df

        # Convert to set for fast lookup
        indices_set = set(row_indices)

        # Get all valid indices
        all_indices = set(range(len(df)))

        if remove:
            # Remove specified indices
            keep_indices = all_indices - indices_set
        else:
            # Keep only specified indices
            keep_indices = indices_set

        # Filter dataframe
        if not keep_indices:
            return df.clear()

        # Use lazy evaluation for better performance
        return df.filter(pl.int_range(0, len(df)).is_in(list(keep_indices)))

    def filter_rows_by_value(self, df: pl.DataFrame, column: str, operator: str, value: Any) -> pl.DataFrame:
        """
        Filter rows based on a column value.

        Args:
            df: Input DataFrame
            column: Column to filter on
            operator: One of '==', '!=', '>', '<', '>=', '<=', 'contains', 'starts_with', 'ends_with'
            value: Value to compare against

        Returns:
            Filtered DataFrame
        """
        if column not in df.columns:
            raise ValueError(f"Column '{column}' not found in dataframe")

        col = pl.col(column)

        if operator in ("==", "!=", ">", "<", ">=", "<="):
            value = self._coerce_value_to_dtype(value, df[column].dtype)

        # Handle different operators
        if operator == "==":
            expr = col == value
        elif operator == "!=":
            expr = col != value
        elif operator == ">":
            expr = col > value
        elif operator == "<":
            expr = col < value
        elif operator == ">=":
            expr = col >= value
        elif operator == "<=":
            expr = col <= value
        elif operator == "contains":
            expr = col.str.contains(value, literal=False)
        elif operator == "starts_with":
            expr = col.str.starts_with(value)
        elif operator == "ends_with":
            expr = col.str.ends_with(value)
        elif operator == "is_null":
            expr = blank_expr(col)
        elif operator == "is_not_null":
            expr = ~blank_expr(col)
        else:
            raise ValueError(f"Unknown operator: {operator}")

        return df.filter(expr)

    def join_datasets(self, left_df: pl.DataFrame, right_df: pl.DataFrame, left_key: str, right_key: str, join_type: str = "left", suffix: str = "_right") -> pl.DataFrame:
        """Join two datasets by a key column. "semi"/"anti" are polars'
        native match/non-match filters (rows in the left dataset that do, or don't,
        have a matching key in the right one), just built on polars' own
        join strategies rather than a bespoke comparison routine."""
        if left_df is None:
            raise ValueError("Left dataframe is None")
        if right_df is None:
            raise ValueError("Right dataframe is None")

        # Map join type to polars' native join strategy.
        join_map = {
            "left": "left",
            "right": "right",
            "inner": "inner",
            "outer": "outer",
            "cross": "cross",
            "semi": "semi",
            "anti": "anti",
        }

        strategy = join_map.get(join_type, "left")

        # Perform the join
        if strategy == "cross":
            return left_df.join(right_df, how=strategy, suffix=suffix)
        elif strategy in ("semi", "anti"):
            # semi/anti only ever return left-side columns (there's nothing
            # from the right to suffix-collide with), so suffix is unused.
            return left_df.join(right_df, left_on=left_key, right_on=right_key, how=strategy)
        else:
            return left_df.join(right_df, left_on=left_key, right_on=right_key, how=strategy, suffix=suffix)

    def append_datasets(self, dataframes: List[pl.DataFrame], align_columns: bool = True, fill_missing: bool = True) -> pl.DataFrame:
        """Append/stack multiple datasets vertically"""
        if not dataframes:
            raise ValueError("No dataframes provided")

        if len(dataframes) == 1:
            return dataframes[0].clone()

        # Clone all dataframes first to avoid modifying originals
        clones = [df.clone() for df in dataframes]

        if align_columns:
            # Get all unique columns from all dataframes
            all_cols_set = set()
            for df in clones:
                all_cols_set.update(df.columns)
            # Sort columns for consistent ordering
            all_cols = sorted(all_cols_set)

            # Determine target dtype for each column (use first dataframe's dtype)
            column_dtypes = {}
            for col in all_cols:
                for df in clones:
                    if col in df.columns:
                        column_dtypes[col] = df[col].dtype
                        break
                if col not in column_dtypes:
                    column_dtypes[col] = pl.String

            # For each dataframe, add missing columns and cast to match target dtypes
            for i, df in enumerate(clones):
                new_cols = []
                for col in all_cols:
                    if col not in df.columns:
                        # Add missing column with nulls of correct dtype
                        new_cols.append(pl.lit(None, dtype=column_dtypes[col]).alias(col))
                    else:
                        # Cast existing column to target dtype
                        target_dtype = column_dtypes[col]
                        if df[col].dtype != target_dtype:
                            try:
                                new_cols.append(pl.col(col).cast(target_dtype))
                            except:
                                # If cast fails, use null column
                                new_cols.append(pl.lit(None, dtype=target_dtype).alias(col))
                        else:
                            new_cols.append(pl.col(col))
                # Add all new columns at once
                df = df.with_columns(new_cols)
                # Select columns in the same order for all dataframes
                df = df.select(all_cols)
                clones[i] = df

        # Use polars vstack which requires matching schemas
        result = clones[0]
        for df in clones[1:]:
            result = result.vstack(df, in_place=False)

        return result

    def compare_datasets(self, left_df: pl.DataFrame, right_df: pl.DataFrame, key_columns: List[str],
                         compare_columns: List[str] = None, suffix: str = "_right") -> pl.DataFrame:
        """Cell-by-cell comparison of two datasets by key. Classifies every row by
        `_diff_status`: "only_in_left", "only_in_right", "matched_same", or
        "matched_different" (with `_diff_columns` listing which compared
        columns actually differ). Built on polars' own anti/inner joins
        rather than a bespoke row-matching routine."""
        if not key_columns:
            raise ValueError("At least one key column is required to compare datasets.")

        only_left = left_df.join(right_df, on=key_columns, how="anti").with_columns(
            pl.lit("only_in_left").alias("_diff_status"),
            pl.lit("").alias("_diff_columns"),
        )
        only_right = right_df.join(left_df, on=key_columns, how="anti").with_columns(
            pl.lit("only_in_right").alias("_diff_status"),
            pl.lit("").alias("_diff_columns"),
        )

        matched = left_df.join(right_df, on=key_columns, how="inner", suffix=suffix)

        if compare_columns is None:
            compare_columns = [c for c in left_df.columns if c not in key_columns and c in right_df.columns]

        diff_exprs = []
        for c in compare_columns:
            right_col = f"{c}{suffix}"
            if right_col not in matched.columns:
                continue
            diff_exprs.append(
                pl.when(pl.col(c) != pl.col(right_col)).then(pl.lit(c)).otherwise(pl.lit(None))
            )

        if diff_exprs:
            matched = matched.with_columns(
                pl.concat_list(diff_exprs).list.drop_nulls().list.join(", ").alias("_diff_columns")
            )
        else:
            matched = matched.with_columns(pl.lit("").alias("_diff_columns"))

        matched = matched.with_columns(
            pl.when(pl.col("_diff_columns") == "")
            .then(pl.lit("matched_same"))
            .otherwise(pl.lit("matched_different"))
            .alias("_diff_status")
        )

        # only_left/only_right and matched have different (non-overlapping)
        # sets of columns - diagonal_relaxed fills the gaps with nulls
        # instead of erroring, which is exactly what a diff report wants.
        return pl.concat([only_left, only_right, matched], how="diagonal_relaxed")

    def fuzzy_match_datasets(self, left_df: pl.DataFrame, right_df: pl.DataFrame, left_column: str,
                             right_column: str, threshold: float = 0.8, suffix: str = "_right",
                             max_matches_per_row: int = 1) -> pl.DataFrame:
        """Approximate/fuzzy text matching between two datasets (the classic fraud
        test: does this vendor's address approximately match an
        employee's, even when it's not typed identically). Uses the
        standard library's difflib ratio (0-1, comparable across different
        string lengths) rather than a raw edit-distance count, so no new
        dependency (rapidfuzz/python-Levenshtein) is needed for this.
        Deliberately bounded: this is an O(rows_left * rows_right) string
        comparison, not viable much past a few thousand rows per side."""
        import difflib

        left_vals = left_df[left_column].cast(pl.Utf8).fill_null("").to_list()
        right_vals = right_df[right_column].cast(pl.Utf8).fill_null("").to_list()

        if len(left_vals) * len(right_vals) > 2_000_000:
            raise ValueError(
                f"Fuzzy matching {len(left_vals):,} x {len(right_vals):,} rows is too large to run "
                f"interactively (limit ~2,000,000 comparisons) - filter one side down first."
            )

        matcher = difflib.SequenceMatcher()
        left_indices, right_indices, scores = [], [], []
        for i, lv in enumerate(left_vals):
            if not lv:
                continue
            lv_lower = lv.lower()
            matcher.set_seq2(lv_lower)
            candidates = []
            for j, rv in enumerate(right_vals):
                if not rv:
                    continue
                matcher.set_seq1(rv.lower())
                # quick_ratio() is a cheap upper bound - skip the full
                # (more expensive) ratio() computation whenever it can't
                # possibly clear the threshold.
                if matcher.quick_ratio() < threshold:
                    continue
                score = matcher.ratio()
                if score >= threshold:
                    candidates.append((j, score))
            candidates.sort(key=lambda t: t[1], reverse=True)
            for j, score in candidates[:max_matches_per_row]:
                left_indices.append(i)
                right_indices.append(j)
                scores.append(score)

        right_renamed_cols = {c: f"{c}{suffix}" for c in right_df.columns}
        if not left_indices:
            empty_right = right_df.head(0).rename(right_renamed_cols)
            return pl.concat([left_df.head(0), empty_right], how="horizontal").with_columns(
                pl.lit(None, dtype=pl.Float64).alias("match_score")
            )

        left_part = left_df[left_indices]
        right_part = right_df[right_indices].rename(right_renamed_cols)
        result = pl.concat([left_part, right_part], how="horizontal")
        return result.with_columns(pl.Series("match_score", scores)).sort("match_score", descending=True)

    def forward_fill_column(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Carries the last non-null value in `column` forward to fill
        subsequent nulls - the standard fix for a GL/JE export where
        header fields (entry number, date, description, preparer) are
        printed only on the first line of a multi-line entry and left
        blank on continuation lines, rather than repeated."""
        return df.with_columns(pl.col(column).fill_null(strategy="forward"))

    def combine_debit_credit(self, df: pl.DataFrame, debit_column: str, credit_column: str,
                             output_column: str = "amount", drop_source: bool = True) -> pl.DataFrame:
        """Collapses a Debit/Credit column pair into one signed amount
        column (debit positive, credit negative) - the standard GL
        layout, and what every amount-based test (Benford, outliers,
        sampling) needs to run against a single numeric column. Casts
        both columns to numeric first (strict=False) since a fresh raw
        import - or anything that's been through promote_row_header,
        which casts every column to String - never arrives already
        numeric-typed."""
        debit_numeric = pl.col(debit_column).cast(pl.Utf8).str.strip_chars().cast(pl.Float64, strict=False)
        credit_numeric = pl.col(credit_column).cast(pl.Utf8).str.strip_chars().cast(pl.Float64, strict=False)
        result = df.with_columns(
            (debit_numeric.fill_null(0) - credit_numeric.fill_null(0)).alias(output_column)
        )
        if drop_source:
            result = result.drop([debit_column, credit_column])
        return result

    def extract_hierarchy_level(self, df: pl.DataFrame, column: str, level_column: str = "level",
                                strip_indent: bool = True, indent_size: int = None) -> pl.DataFrame:
        """Extracts the leading-whitespace depth of `column`'s values into
        a new integer column - the standard way an account/line-item
        hierarchy (trial balance, financial statement, chart of accounts)
        is encoded via indentation rather than an explicit level field.
        If indent_size isn't given, it's inferred as the smallest
        non-zero indent actually seen (assumed to be one hierarchy
        level)."""
        values = df[column].to_list()
        raw_indents = [len(v) - len(v.lstrip(' ')) if v is not None else 0 for v in values]
        nonzero_indents = [i for i in raw_indents if i > 0]
        effective_indent_size = indent_size or (min(nonzero_indents) if nonzero_indents else 1)
        levels = [i // effective_indent_size for i in raw_indents]

        result = df.with_columns(pl.Series(name=level_column, values=levels))
        if strip_indent:
            stripped = [v.lstrip(' ') if v is not None else v for v in values]
            result = result.with_columns(pl.Series(name=column, values=stripped))
        return result

    def map_column_values(self, df: pl.DataFrame, column: str, mapping: Dict[str, str],
                          output_column: str = None, default: str = None) -> pl.DataFrame:
        """Maps every value in `column` through an explicit dict - e.g. an
        account name to its financial-statement category ("Prepaid
        Insurance" -> "Current Assets"). Used to turn an AI-suggested
        classification into a real, inspectable Applied Step: the actual
        mapping dict is the params of this step, not a black box, exactly
        like every other AI-assisted step in this app."""
        output_column = output_column or column
        # A value the mapping doesn't mention keeps its original value unless
        # a default is given: never turn unmapped values into blanks silently.
        fallback = pl.lit(default) if default is not None else pl.col(column).cast(pl.Utf8)
        return df.with_columns(
            pl.col(column).cast(pl.Utf8).replace_strict(mapping, default=fallback).alias(output_column)
        )

    def split_sheet(self, df: pl.DataFrame, column: str) -> List[tuple]:
        """
        Split a dataframe into multiple dataframes based on unique values in a column.

        Args:
            df: The source Polars DataFrame
            column: The column name to split by

        Returns:
            List of tuples: [(dataset_name, dataframe), ...]
        """
        if column not in df.columns:
            raise ValueError(f"Column '{column}' not found in dataframe")

        # Get unique values and sort them
        unique_values = df[column].unique(maintain_order=True).to_list()
        unique_values.sort()

        result = []
        for value in unique_values:
            # Filter dataframe for this value
            filtered_df = df.filter(pl.col(column) == value)
            # Create dataset name (sanitize the value for use as name)
            safe_name = str(value).strip()
            result.append((safe_name, filtered_df))

        return result

    def group_summary(self, df: pl.DataFrame, group_columns: List[str], value_column: str, aggregations: List[str] = None) -> pl.DataFrame:
        """Create group summary with aggregations"""
        agg_map = {
            "sum": pl.sum, "mean": pl.mean, "count": pl.count,
            "min": pl.min, "max": pl.max, "std": pl.std,
            "median": pl.median, "first": pl.first, "last": pl.last
        }

        aggs = []
        for agg in aggregations or ["sum", "count"]:
            if agg in agg_map:
                aggs.append(agg_map[agg](value_column).alias(f"{value_column}_{agg}"))

        return df.group_by(group_columns, maintain_order=True).agg(*aggs)

    def stratification(self, df: pl.DataFrame, column: str, strata: List[float], value_column: str = None, include_counts: bool = True) -> pl.DataFrame:
        """Create stratified summary by value ranges"""
        # N bin edges produce N+1 categories (below the first edge, between
        # each pair, above the last) - `pl.cut` is also gone as a top-level
        # function in current polars; it's now the Expr/Series method used
        # below.
        strata = sorted(strata)
        labels = [f"< {strata[0]}"]
        for i in range(len(strata) - 1):
            labels.append(f"{strata[i]}-{strata[i+1]}")
        labels.append(f"> {strata[-1]}")

        # Create strata column
        result = df.with_columns(
            pl.col(column).cut(strata, labels=labels).alias("_stratum")
        )

        # Create summary
        if value_column:
            agg_map = {"sum": pl.sum, "mean": pl.mean, "count": pl.count, "min": pl.min, "max": pl.max}
            aggs = [agg_map["sum"](value_column).alias(f"{value_column}_sum") for _ in [1]] if "sum" in agg_map else []

            return result.group_by("_stratum", maintain_order=True).agg(
                pl.col(value_column).sum().alias(f"{value_column}_sum"),
                pl.col(value_column).mean().alias(f"{value_column}_mean"),
                pl.col(value_column).count().alias("count")
            )
        return result.group_by("_stratum", maintain_order=True).agg(pl.count().alias("count"))

    def aging_analysis(self, df: pl.DataFrame, date_column: str, as_of_date: str = None,
                        boundaries: List[float] = None, value_column: str = None,
                        include_counts: bool = True) -> pl.DataFrame:
        """Classic AR/AP aging report: buckets rows by the age (in days) of
        a date column as of a reference date (default today), and
        summarizes count/sum/mean per bucket. Negative ages (the date is after the
        as-of date, i.e. not yet due) fall into their own leading bucket."""
        import datetime as dt

        boundaries = sorted(boundaries) if boundaries else [0, 30, 60, 90]
        ref_date = dt.date.fromisoformat(as_of_date) if as_of_date else dt.date.today()

        working = df.with_columns(
            (pl.lit(ref_date) - pl.col(date_column).cast(pl.Date, strict=False)).dt.total_days().alias("_age_days")
        )

        # Buckets are right-closed - (0, 30] is ages 1 to 30 - so the labels
        # say exactly that, in whole days ("1–30 days", not "0.0-30.0 days").
        g = lambda v: f"{v:g}"
        nxt = lambda v: g(v + 1) if float(v).is_integer() else f"over {g(v)}"
        labels = ["Not yet due"] if boundaries[0] <= 0 else [f"Up to {g(boundaries[0])} days"]
        for i in range(len(boundaries) - 1):
            labels.append(f"{nxt(boundaries[i])}–{g(boundaries[i+1])} days")
        labels.append(f"Over {g(boundaries[-1])} days")

        working = working.with_columns(
            pl.col("_age_days").cut(boundaries, labels=labels).alias("_age_bucket")
        )

        if value_column:
            agg = [
                pl.col(value_column).sum().alias(f"{value_column}_sum"),
                pl.col(value_column).mean().alias(f"{value_column}_mean"),
            ]
        else:
            agg = []
        if include_counts or not value_column:
            agg.append(pl.len().alias("count"))

        return working.group_by("_age_bucket", maintain_order=True).agg(agg).sort("_age_bucket")

    def cross_tabulation(self, df: pl.DataFrame, rows: str, columns: str, values: str = None, agg_function: str = "count", show_percentages: bool = False, percentages_by: str = "total") -> pl.DataFrame:
        """Create cross-tabulation (contingency table)"""
        if values:
            agg_map = {"sum": "sum", "mean": "mean", "min": "min", "max": "max", "count": "count"}
            agg = agg_map.get(agg_function, "count")
            result = df.pivot(values=values, index=rows, columns=columns, aggregate_function=agg)
        else:
            result = df.pivot(index=rows, columns=columns, aggregate_function="count")

        if show_percentages:
            # Calculate percentages based on totals
            for col in result.columns:
                if col != rows:
                    total = result[col].sum()
                    result = result.with_columns(
                        (pl.col(col) / total * 100).alias(f"{col}_pct")
                    )

        return result

    def trend_analysis(self, df: pl.DataFrame, date_column: str, value_column: str, period: str = "month", aggregations: List[str] = None, include_trendline: bool = False, trend_type: str = "linear") -> pl.DataFrame:
        """Create time-based trend analysis"""
        period_map = {"day": "1d", "week": "1w", "month": "1mo", "quarter": "1q", "year": "1y"}

        # Group by period start (keeps different years apart)
        grouper = pl.col(date_column).dt.truncate(period_map.get(period, "1mo"))

        agg_map = {"sum": pl.sum, "mean": pl.mean, "count": pl.count, "min": pl.min, "max": pl.max}
        aggs = [agg_map.get(a, pl.sum)(value_column).alias(f"{value_column}_{a}") for a in (aggregations or ["sum", "mean"])]

        result = df.group_by(grouper.alias("_period"), maintain_order=True).agg(*aggs).sort("_period")

        if include_trendline:
            # Simple linear trend calculation
            result = result.with_columns(
                (pl.col(f"{value_column}_{aggregations[0] if aggregations else 'sum'}").rank() * 0.1).alias("trend_value")
            )

        return result.rename({"_period": date_column})

    def top_bottom_items(self, df: pl.DataFrame, column: str, value_column: str, n: int, rank_type: str = "top", tie_break: str = "keep_all") -> pl.DataFrame:
        """Get top or bottom N items"""
        sorted_df = df.sort(value_column, descending=(rank_type == "top"))

        if tie_break == "keep_all":
            # Get all items that would be in top N (including ties)
            if rank_type == "top":
                threshold = sorted_df[value_column][min(n-1, len(sorted_df)-1)] if n <= len(sorted_df) else sorted_df[value_column][-1]
                return sorted_df.filter(pl.col(value_column) >= threshold)
            else:
                threshold = sorted_df[value_column][min(n-1, len(sorted_df)-1)] if n <= len(sorted_df) else sorted_df[value_column][-1]
                return sorted_df.filter(pl.col(value_column) <= threshold)
        else:
            return sorted_df.head(n)

    def sampling(self, df: pl.DataFrame, method: str = "random", sample_size: int = None, percentage: float = None, stratify_column: str = None, value_column: str = None, random_seed: int = None, output_type: str = "sample_view") -> pl.DataFrame:
        """Create sample of data"""
        import numpy as np

        n = sample_size or int(len(df) * (percentage or 10) / 100)

        if method == "random":
            if random_seed:
                np.random.seed(random_seed)
            indices = np.random.choice(len(df), size=min(n, len(df)), replace=False)
            return df[indices]

        elif method == "stratified":
            if stratify_column:
                # Sample proportionally from each stratum
                strata = df.group_by(stratify_column, maintain_order=True).agg(pl.len().alias("count"))
                total = strata["count"].sum()
                samples = []
                for row in strata.iter_rows(named=True):
                    stratum_size = int(n * row["count"] / total) or 1
                    stratum_df = df.filter(pl.col(stratify_column) == row[stratify_column])
                    if random_seed:
                        np.random.seed(random_seed + row["count"])
                    indices = np.random.choice(len(stratum_df), size=min(stratum_size, len(stratum_df)), replace=False)
                    samples.append(stratum_df[indices])
                return pl.concat(samples) if samples else df.head(0)

        elif method == "systematic":
            step = max(1, len(df) // n)
            start = np.random.randint(0, step) if random_seed else 0
            return df[start::step]

        elif method == "cluster":
            # Simple cluster sampling - sample every kth group
            if stratify_column:
                unique_vals = df[stratify_column].unique(maintain_order=True).to_list()
                n_clusters = max(1, len(unique_vals) // 4)
                selected = np.random.choice(unique_vals, size=n_clusters, replace=False) if random_seed is None else unique_vals[:n_clusters]
                return df.filter(pl.col(stratify_column).is_in(selected))

        elif method == "monetary_unit":
            # Monetary Unit Sampling (MUS/PPS): classic substantive-testing
            # technique where each *dollar*, not each row, is a sampling
            # unit - so a row with a larger absolute value is proportionally
            # more likely to land on a selection point, and any row whose
            # value alone exceeds the sampling interval is selected with
            # certainty (a "high-value" item). Implemented as fixed-interval
            # selection over the cumulative value: pick a random start in
            # [0, interval), then walk the cumulative sum at start,
            # start+interval, start+2*interval, ... .
            if not value_column:
                raise ValueError("Monetary Unit Sampling requires a value column (the dollar amount to sample against).")
            if random_seed is not None:
                np.random.seed(random_seed)

            values = df[value_column].fill_null(0).cast(pl.Float64).abs().to_numpy()
            total = float(values.sum())
            if total <= 0 or n <= 0 or len(df) == 0:
                return df.head(0)

            interval = total / n
            start = np.random.uniform(0, interval)
            selection_points = start + interval * np.arange(n)
            cumulative = np.cumsum(values)
            hit_indices = np.searchsorted(cumulative, selection_points, side="left")
            hit_indices = np.clip(hit_indices, 0, len(df) - 1)

            # A single high-value row can span multiple selection points -
            # it's still only one physical item to examine, but count how
            # many points it absorbed so the auditor can see which items
            # were selected with certainty (times_hit > 1).
            unique_indices, hit_counts = np.unique(hit_indices, return_counts=True)
            order = np.argsort(unique_indices)
            result = df[unique_indices[order].tolist()]
            return result.with_columns(pl.Series("mus_times_hit", hit_counts[order].tolist()))

        return df.head(n)

    # ============================================================================
    # PIVOT/UNPIVOT IMPLEMENTATIONS
    # ============================================================================

    def pivot(self, df: pl.DataFrame, index: List[str], columns, values, aggregate: str = 'first') -> pl.DataFrame:
        """Create pivot table.

        index/columns/values each accept either a single column name or a
        list of them. Polars' own pivot() supports both: a list of
        `values` produces one set of pivoted columns per value column,
        and a list of `columns` produces a composite/tuple column header.

        aggregate maps to Polars' aggregate_function values via
        _pivot_aggregate_function()/_pivot_aggregate_expr(), which also
        handle "average" (mapped to "mean", since Polars only recognizes
        "mean") and "distinct_count" (which has no matching Polars
        string literal and requires an aggregation expression instead).

        When columns is empty (no pivot header column selected), this
        falls back to an equivalent group_by/agg, since Polars' pivot()
        requires a non-empty `on` argument.
        """
        index_cols = index if isinstance(index, list) else [index]
        value_cols = values if isinstance(values, list) else [values]
        if not columns:
            return df.group_by(index_cols, maintain_order=True).agg([
                self._pivot_aggregate_expr(aggregate, v).alias(f"{v}_{aggregate}") for v in value_cols
            ])
        return df.pivot(
            on=columns, index=index, values=values,
            aggregate_function=self._pivot_aggregate_function(aggregate),
        )

    @staticmethod
    def _pivot_aggregate_function(aggregate: str):
        """The aggregate_function value Polars' own pivot() expects for
        one of PivotTableDialog's aggregation choices - see pivot()'s
        docstring for why "average" and "distinct_count" need special
        handling rather than a plain string-literal lookup."""
        agg_map = {
            'sum': 'sum', 'mean': 'mean', 'average': 'mean', 'median': 'median',
            'min': 'min', 'max': 'max', 'count_rows': 'len',
            'first': 'first', 'last': 'last',
        }
        if aggregate == 'distinct_count':
            return pl.element().n_unique()
        if aggregate == 'count':
            # Excel/pandas convention: "Count" excludes nulls, "Count
            # Rows" doesn't - Polars' only matching string literal, "len",
            # is the latter, so "count" needs its own expression.
            return pl.element().count()
        return agg_map.get(aggregate, 'first')

    @staticmethod
    def _pivot_aggregate_expr(aggregate: str, column: str) -> pl.Expr:
        """The equivalent of _pivot_aggregate_function(), as a plain
        pl.col(column).<method>() expression for the group_by/agg
        fallback path above, since that path can't use pl.element()."""
        col = pl.col(column)
        expr_map = {
            'sum': col.sum(), 'mean': col.mean(), 'average': col.mean(),
            'median': col.median(), 'min': col.min(), 'max': col.max(),
            'count': col.count(), 'count_rows': col.len(),
            'distinct_count': col.n_unique(),
            'first': col.first(), 'last': col.last(),
        }
        return expr_map.get(aggregate, col.first())

    def unpivot(self, df: pl.DataFrame, id_vars: List[str], value_vars: List[str] = None, var_name: str = "variable", value_name: str = "value") -> pl.DataFrame:
        """Unpivot (melt) a DataFrame."""
        if value_vars is None:
            value_vars = [c for c in df.columns if c not in id_vars]
        return df.melt(id_vars=id_vars, value_vars=value_vars, variable_name=var_name, value_name=value_name)

    # ============================================================================
    # FILTER/SORT IMPLEMENTATIONS
    # ============================================================================

    @staticmethod
    def _coerce_value_to_dtype(value, dtype):
        """Convert a raw (typically string, from a QLineEdit) filter value
        to match a column's dtype — polars refuses to compare a string
        against a numeric column ("cannot compare string with numeric type"),
        so every numeric-comparison filter needs this, not just the
        Filter/Audit Flag dialogs' multi-condition builder."""
        if dtype.is_float():
            try:
                return float(value)
            except (TypeError, ValueError):
                return value
        if dtype.is_integer():
            try:
                return int(float(value))
            except (TypeError, ValueError):
                return value
        return value

    def _build_condition_expr(self, df: pl.DataFrame, conditions: list, combine_operator: str = "AND"):
        """Build a single combined polars boolean expression from a list of
        {column, operator, value} conditions — shared by the Filter and
        Audit Flag dialogs, which only differ in what they do with the
        resulting boolean mask (filter vs. flag)."""
        coerce = self._coerce_value_to_dtype

        exprs = []
        for cond in conditions:
            column = cond.get("column")
            operator = cond.get("operator")
            value = cond.get("value", "")
            if not column or column not in df.columns:
                continue

            col = pl.col(column)
            dtype = df[column].dtype

            if operator in ("==", "!=", ">", ">=", "<", "<="):
                coerced = coerce(value, dtype)
                # A numeric column whose value couldn't be coerced (e.g. the
                # value field is empty or not-yet-a-number while the user is
                # mid-typing, in a live preview) can't be compared at all —
                # skip the condition rather than build a doomed comparison
                # that would crash with "cannot compare string with numeric
                # type" the moment it's evaluated.
                if dtype.is_numeric() and isinstance(coerced, str):
                    continue
                if operator == "==":
                    exprs.append(col == coerced)
                elif operator == "!=":
                    exprs.append(col != coerced)
                elif operator == ">":
                    exprs.append(col > coerced)
                elif operator == ">=":
                    exprs.append(col >= coerced)
                elif operator == "<":
                    exprs.append(col < coerced)
                elif operator == "<=":
                    exprs.append(col <= coerced)
            elif operator == "contains":
                exprs.append(col.cast(pl.Utf8).str.contains(str(value), literal=True))
            elif operator == "not_contains":
                exprs.append(~col.cast(pl.Utf8).str.contains(str(value), literal=True))
            elif operator == "starts_with":
                exprs.append(col.cast(pl.Utf8).str.starts_with(str(value)))
            elif operator == "ends_with":
                exprs.append(col.cast(pl.Utf8).str.ends_with(str(value)))
            elif operator == "is_null":
                exprs.append(blank_expr(col))
            elif operator == "is_not_null":
                exprs.append(~blank_expr(col))
            elif operator == "in_list":
                items = [v.strip() for v in str(value).split(",") if v.strip()]
                exprs.append(col.cast(pl.Utf8).is_in(items))
            elif operator == "between":
                parts = [v.strip() for v in str(value).split(",")]
                if len(parts) == 2:
                    lo, hi = coerce(parts[0], dtype), coerce(parts[1], dtype)
                    exprs.append((col >= lo) & (col <= hi))

        if not exprs:
            return None

        combined = exprs[0]
        for e in exprs[1:]:
            combined = (combined & e) if combine_operator == "AND" else (combined | e)
        return combined

    def apply_advanced_filter(self, df: pl.DataFrame, conditions: list, combine_operator: str = "AND") -> pl.DataFrame:
        """Apply a multi-condition filter (combined with AND/OR) — the
        real implementation behind the Filter dialog's condition builder."""
        if not conditions:
            return df
        combined = self._build_condition_expr(df, conditions, combine_operator)
        return df.filter(combined) if combined is not None else df

    def column_value_filter(self, df: pl.DataFrame, column: str, allowed_values: list,
                             allow_blank: bool = True) -> pl.DataFrame:
        """Keep only rows whose value in `column` is one of `allowed_values`
        (an Excel AutoFilter-style checklist) — the real implementation
        behind the column header's funnel-icon filter, now a real,
        replayable pipeline step instead of a view-only display filter."""
        if column not in df.columns:
            return df
        col_expr = pl.col(column).cast(pl.Utf8, strict=False)
        mask = col_expr.is_in(allowed_values)
        if allow_blank:
            mask = mask | blank_expr(pl.col(column))
        return df.filter(mask)

    def flag_rows(self, df: pl.DataFrame, conditions: list, combine_operator: str = "AND",
                  flag_col: str = "flagged") -> pl.DataFrame:
        """Add a boolean column marking which rows match one or more
        conditions (AND/OR) — an audit trail of what was flagged and why,
        without discarding any rows the way Filter does."""
        if not conditions:
            return df.with_columns(pl.lit(False).alias(flag_col))
        combined = self._build_condition_expr(df, conditions, combine_operator)
        if combined is None:
            return df.with_columns(pl.lit(False).alias(flag_col))
        return df.with_columns(combined.alias(flag_col))

    def sort_rows(self, df: pl.DataFrame, column: str, ascending: bool = True) -> pl.DataFrame:
        """Sort rows by column"""
        return df.sort(column, descending=not ascending)

    def select_n_rows(self, df: pl.DataFrame, selection_type: str, n: int,
                       random_seed: int = None, step: int = 1) -> pl.DataFrame:
        """Keep a subset of rows: the first/last N, N at random, or every Nth."""
        if selection_type == "first":
            return df.head(n)
        elif selection_type == "last":
            return df.tail(n)
        elif selection_type == "random":
            return df.sample(n=min(n, df.height), seed=random_seed)
        elif selection_type == "every_nth":
            return df.gather_every(max(1, step)).head(n) if n else df.gather_every(max(1, step))
        return df

    def query_sheet(self, df: pl.DataFrame, condition: str, sort_by: List[str] = None,
                     sort_order: str = "asc", select_columns: List[str] = None) -> pl.DataFrame:
        """Filter by a polars expression condition, then optionally sort and select columns."""
        try:
            result = df.filter(eval(_resolve_col_shorthand(condition)))
        except Exception as e:
            raise ValueError(f"Invalid filter condition: {e}")
        if sort_by:
            result = result.sort(sort_by, descending=(sort_order == "desc"))
        if select_columns:
            result = result.select(select_columns)
        return result



    # =========================================================================
    # TEXT EXTRACTION OPERATIONS (LEFT/RIGHT/MID style)
    # =========================================================================

    def extract_first_chars(self, df: pl.DataFrame, column: str, num_chars: int = 1, output_col: str = None) -> pl.DataFrame:
        """Extract first N characters from text (LEFT-style)"""
        output_col = output_col or f"{column}_left"
        return df.with_columns(
            pl.col(column).str.slice(offset=0, length=num_chars).alias(output_col)
        )

    def extract_last_chars(self, df: pl.DataFrame, column: str, num_chars: int = 1, output_col: str = None) -> pl.DataFrame:
        """Extract last N characters from text (RIGHT-style)"""
        output_col = output_col or f"{column}_right"
        return df.with_columns(
            pl.col(column).str.slice(offset=-num_chars).alias(output_col)
        )

    def extract_middle_chars(self, df: pl.DataFrame, column: str, start_pos: int = 1, num_chars: int = 1, output_col: str = None) -> pl.DataFrame:
        """Extract characters from the middle of text (MID-style)"""
        output_col = output_col or f"{column}_mid"
        offset = max(0, start_pos - 1)
        return df.with_columns(
            pl.col(column).str.slice(offset=offset, length=num_chars).alias(output_col)
        )

    # =========================================================================
    # MATH OPERATIONS - MODULO & POWER
    # =========================================================================

    def modulo(self, df: pl.DataFrame, column: str, divisor: int, output_col: str = None) -> pl.DataFrame:
        """Calculate remainder after division"""
        output_col = output_col or f"{column}_mod"
        col_dtype = df[column].dtype

        # Check if column is date/datetime type - modulo not applicable
        if col_dtype in [pl.Date, pl.Datetime]:
            # Return original column with warning indicator
            return df.with_columns(
                pl.lit(None, dtype=pl.Int64).alias(output_col)
            )

        return df.with_columns(
            (pl.col(column) % divisor).alias(output_col)
        )

    def power(self, df: pl.DataFrame, column: str, exponent: int, output_col: str = None) -> pl.DataFrame:
        """Raise value to a specified power"""
        output_col = output_col or f"{column}_power"
        return df.with_columns(
            (pl.col(column) ** exponent).alias(output_col)
        )

    # =========================================================================
    # PREFIX/SUFFIX OPERATIONS
    # =========================================================================

    def add_prefix(self, df: pl.DataFrame, column: str, prefix: str, output_col: str = None) -> pl.DataFrame:
        """Add prefix to text"""
        output_col = output_col or f"{column}_prefixed"
        return df.with_columns(
            (pl.lit(prefix) + pl.col(column)).alias(output_col)
        )

    def add_suffix(self, df: pl.DataFrame, column: str, suffix: str, output_col: str = None) -> pl.DataFrame:
        """Add suffix to text"""
        output_col = output_col or f"{column}_suffixed"
        return df.with_columns(
            (pl.col(column) + pl.lit(suffix)).alias(output_col)
        )

    # =========================================================================
    # REPLACE VALUES OPERATION
    # =========================================================================

    def replace_values(self, df: pl.DataFrame, column: str, find_value: str, replace_value: str = None,
                       case_sensitive: bool = True, replace_with_null: bool = False, output_col: str = None,
                       use_regex: bool = False, whole_word: bool = False) -> pl.DataFrame:
        """Find and replace values in a column.

        replace_with_null=True treats find_value as an exact, whole-value
        match (not a substring/regex pattern) and turns any matching cell
        into a true null, for standardizing ad-hoc missing-value markers
        ("???", "-", "N/A") into real nulls that a numeric cast can then
        handle. Otherwise find_value is a substring/regex pattern replaced
        within each string value, using str.replace_all() so every
        occurrence in a cell is replaced, not just the first.

        case_sensitive=False applies an inline (?i) regex flag.
        use_regex=False (the default) escapes find_value via re.escape()
        first, so a search string containing a regex metacharacter
        (".", "$", "100%", "user.name") is matched literally.
        whole_word=True wraps the pattern in \\b word-boundary anchors.
        """
        output_col = output_col or f"{column}_replaced"

        if replace_with_null:
            col_expr = pl.col(column).cast(pl.Utf8, strict=False)
            match_expr = (col_expr == find_value) if case_sensitive else (col_expr.str.to_lowercase() == find_value.lower())
            return df.with_columns(
                pl.when(match_expr).then(None).otherwise(pl.col(column)).alias(output_col)
            )

        import re as _re
        pattern = find_value if use_regex else _re.escape(find_value)
        if whole_word:
            pattern = rf"\b{pattern}\b"
        if not case_sensitive:
            pattern = f"(?i){pattern}"

        return df.with_columns(
            pl.col(column).str.replace_all(pattern, replace_value or "", literal=False).alias(output_col)
        )

    def standardize_missing_values(self, df: pl.DataFrame, column: str, markers: List[str],
                                   case_sensitive: bool = False) -> pl.DataFrame:
        """Replace any of several ad-hoc missing-value marker tokens
        ("???", "-", "N/A", ...) with a true null, in one step. Matches
        the whole, trimmed cell value, not a substring, so a marker token
        appearing inside a longer real value is left alone."""
        if not markers:
            return df
        col_expr = pl.col(column).cast(pl.Utf8, strict=False).str.strip_chars()
        if case_sensitive:
            match_expr = col_expr.is_in(markers)
        else:
            match_expr = col_expr.str.to_lowercase().is_in([m.lower() for m in markers])
        return df.with_columns(
            pl.when(match_expr).then(None).otherwise(pl.col(column)).alias(column)
        )

    # =========================================================================
    # STANDARDIZATION OPERATIONS
    # =========================================================================

    def minmax_normalize(self, df: pl.DataFrame, column: str, output_col: str = None) -> pl.DataFrame:
        """Scale values to range 0-1 using min-max normalization"""
        output_col = output_col or f"{column}_minmax"
        col_min = df[column].min()
        col_max = df[column].max()
        col_range = col_max - col_min
        if col_range == 0:
            return df.with_columns(
                pl.lit(0.5).alias(output_col)
            )
        return df.with_columns(
            ((pl.col(column) - col_min) / col_range).alias(output_col)
        )
class TransformationStep:
    """Represents a single transformation step in the pipeline."""

    def __init__(self, operation_id: str, params: Dict[str, Any], step_number: int, enabled: bool = True):
        self.operation_id = operation_id
        self.params = params
        self.step_number = step_number
        self.created_columns: List[str] = []
        self.timestamp = datetime.now()
        self.enabled = enabled
        self.execution_time: Optional[float] = None  # seconds, set on apply()
        self.metrics: Dict[str, Any] = {}  # populated by operations that support it (see _metrics_sink)
        # Rows going in and coming out, set on apply(): a step that changes
        # the row count when it isn't meant to is flagged (row_change_note).
        self.rows_in: Optional[int] = None
        self.rows_out: Optional[int] = None


# Operations whose job includes removing rows, or adding them.
ROW_REDUCING_OPERATIONS = {
    "filter_rows", "filter_advanced", "column_value_filter", "remove_rows", "sql_query",
    "group_summary", "top_bottom", "pivot_table", "dedupe", "remove_duplicates", "sample_rows",
}
ROW_ADDING_OPERATIONS = {"unpivot_table", "split_into_rows", "append_datasets", "sql_query"}


def row_change_note(step: "TransformationStep") -> Optional[Tuple[str, str]]:
    """(level, message) when a step's row count change needs the auditor's
    attention, else None. level is "warning" or "info"."""
    a, b = step.rows_in, step.rows_out
    if a is None or b is None or a == b or not step.enabled:
        return None
    op = step.operation_id
    diff = b - a
    if op == "join_datasets":
        if diff > 0:
            return ("warning", f"the join added {diff:,} rows: some keys match more than one row on the other side")
        return ("info", f"{-diff:,} rows had no match and were left out by the join")
    reducing = op in ROW_REDUCING_OPERATIONS or any(w in op for w in ("filter", "dedup", "distinct", "sample"))
    adding = op in ROW_ADDING_OPERATIONS or any(w in op for w in ("forecast", "arima", "explode"))
    if diff < 0 and not reducing:
        return ("warning", f"{-diff:,} rows were lost by a step that isn't meant to remove rows")
    if diff > 0 and not adding:
        return ("warning", f"{diff:,} rows were added by a step that isn't meant to add rows")
    return None


class TransformationPipeline:
    """
    Manages a sequence of transformation steps to be applied to a DataFrame.
    This is a stateful object that holds the original data and the list of steps.
    Tracks created columns and maintains intermediate datasets for inspection.
    """

    def __init__(self, initial_df: pl.DataFrame):
        self.original_df = initial_df
        self.steps: List[TransformationStep] = []
        self._data_processor = DataProcessor()
        self._cache: Dict[int, pl.DataFrame] = {0: initial_df}
        self._column_tracking: Dict[str, Dict] = {}  # column_name -> {'created_by_step': int, 'operation': str}
        # Project-level query parameters (materiality threshold, period dates,
        # etc.) — not persisted per-step, set from the owning Project each
        # time this pipeline becomes active. See set_parameters().
        self.parameters: Dict[str, Any] = {}
        # The app's one shared AIManager, set from main_window.py each time
        # this pipeline becomes active (see set_ai_manager()) — lets the
        # real AI transformation operations (ai_sentiment, ai_classify,
        # etc.) reach the configured provider without DataProcessor needing
        # to construct/own an AIManager itself.
        self.ai_manager = None

    def set_parameters(self, parameters: Dict[str, Any]):
        """Set the project-level parameters available to steps (e.g. SQL
        queries referencing {{materiality_threshold}}) and invalidate the
        cache, since a parameter change can change every step's output."""
        if parameters == self.parameters:
            return
        self.parameters = dict(parameters) if parameters else {}
        self._cache = {k: v for k, v in self._cache.items() if k == 0}

    def set_ai_manager(self, ai_manager):
        """Attach the shared AIManager instance so AI transformation steps
        can make real LLM calls. Does not invalidate the cache — unlike
        set_parameters(), attaching a manager doesn't change what any
        already-computed step produced."""
        self.ai_manager = ai_manager

    def add_step(self, operation_id: str, params: Dict[str, Any]) -> List[str]:
        """
        Adds a new transformation step to the pipeline.

        Args:
            operation_id: The ID of the operation to perform.
            params: The parameters for the operation.

        Returns:
            List of column names created by this step.
        """
        if operation_id not in OPERATION_REGISTRY:
            raise ValueError(f"Operation '{operation_id}' not found in the registry.")

        step_number = len(self.steps) + 1
        step = TransformationStep(operation_id, params, step_number)
        self.steps.append(step)

        # Apply the operation to detect created columns. If this fails,
        # roll the step back out of self.steps rather than leaving a
        # permanently-broken step in the pipeline — otherwise every future
        # apply() (including ones from completely unrelated, valid
        # transformations) would keep re-raising this same failure forever,
        # since apply() always replays from step 1.
        try:
            current_df = self.apply(to_step=step_number)
            created_columns = self._detect_created_columns(step_number - 1, step_number)
        except Exception:
            self.steps.pop()
            raise

        # Update step with created columns
        step.created_columns = created_columns

        # Track column creation
        for col in created_columns:
            self._column_tracking[col] = {
                'created_by_step': step_number,
                'operation': operation_id,
                'params': params.copy()
            }

        # Clear cache from this point forward
        self._cache = {k: v for k, v in self._cache.items() if k <= step_number}

        return created_columns

    def _detect_created_columns(self, from_step: int, to_step: int) -> List[str]:
        """
        Detect which columns were created between two pipeline steps.

        Args:
            from_step: The step number before the operation (0-based).
            to_step: The step number after the operation (0-based).

        Returns:
            List of newly created column names.
        """
        df_before = self.apply(to_step=from_step)
        df_after = self.apply(to_step=to_step)

        columns_before = set(df_before.columns)
        columns_after = set(df_after.columns)

        return list(columns_after - columns_before)

    def apply(self, to_step: Optional[int] = None) -> pl.DataFrame:
        """
        Applies the transformations in the pipeline sequentially.

        Args:
            to_step: If specified, applies transformations up to and including
                      this step number (1-based). If None, applies all steps.

        Returns:
            The transformed Polars DataFrame.
        """
        target_step_idx = len(self.steps) if to_step is None else to_step

        if target_step_idx in self._cache:
            return self._cache[target_step_idx]

        # Find the latest cached step before the target
        start_step_idx = max([k for k in self._cache.keys() if k < target_step_idx], default=0)
        current_df = self._cache[start_step_idx]

        # Apply steps from the cached point up to the target
        for i in range(start_step_idx, target_step_idx):
            step = self.steps[i]
            step.rows_in = current_df.height
            if step.enabled:
                start_time = time.perf_counter()
                # Merge in current parameters without mutating step.params
                # (which is what gets persisted) — only sql_query reads
                # '_pipeline_parameters' today. '_metrics_sink' is a fresh
                # dict each run that operations supporting a companion
                # report (regression/tree/clustering models, etc.) can fill
                # in with metrics that don't fit in a dataframe column
                # (R², feature importances, cluster centers...) — ignored by
                # every operation that doesn't ask for it.
                metrics_sink: Dict[str, Any] = {}
                call_params = {**step.params, '_metrics_sink': metrics_sink, '_ai_manager': self.ai_manager}
                if self.parameters:
                    call_params['_pipeline_parameters'] = self.parameters
                current_df = self._data_processor.apply_operation(
                    current_df,
                    step.operation_id,
                    call_params
                )
                step.execution_time = time.perf_counter() - start_time
                step.metrics = plain_metrics(metrics_sink)
            else:
                # Disabled steps pass the dataframe through unchanged —
                # lets a user turn a step off without losing/reordering it.
                step.execution_time = None
            step.rows_out = current_df.height
            # Cache the result of this step
            self._cache[i + 1] = current_df

        return current_df

    def get_steps(self) -> List[TransformationStep]:
        """Returns the list of applied steps."""
        return self.steps

    def get_dataframe_at_step(self, step_num: int) -> pl.DataFrame:
        """
        Returns the state of the DataFrame at a specific step in the pipeline.

        Args:
            step_num: The step number (0 for original data, 1 for after first step, etc.).

        Returns:
            The DataFrame at the specified step.
        """
        if step_num < 0 or step_num > len(self.steps):
            raise IndexError("Step number is out of range.")

        return self.apply(to_step=step_num)

    def get_column_info(self, column_name: str) -> Optional[Dict]:
        """
        Get information about when and how a column was created.

        Args:
            column_name: Name of the column to query.

        Returns:
            Dictionary with creation info or None if column is original.
        """
        return self._column_tracking.get(column_name)

    def get_created_columns_at_step(self, step_num: int) -> List[str]:
        """
        Get the list of columns created at a specific step.

        Args:
            step_num: The step number (1-based).

        Returns:
            List of column names created at that step.
        """
        if 1 <= step_num <= len(self.steps):
            return self.steps[step_num - 1].created_columns
        return []

    def get_all_created_columns(self) -> Dict[int, List[str]]:
        """
        Get all columns created in the pipeline, organized by step.

        Returns:
            Dictionary mapping step numbers to lists of created column names.
        """
        return {step.step_number: step.created_columns for step in self.steps}

    def set_step_enabled(self, step_number: int, enabled: bool):
        """Enable or disable a step (1-based step_number) without removing it.

        A disabled step is skipped by apply() — the dataframe passes through
        unchanged at that point in the pipeline — so later steps still run
        against whatever columns remain, exactly like re-running the pipeline
        with that step deleted, but reversible.
        """
        if step_number < 1 or step_number > len(self.steps):
            raise IndexError("Step number is out of range.")

        step = self.steps[step_number - 1]
        if step.enabled == enabled:
            return
        step.enabled = enabled
        # Invalidate cached results from this step onward — everything after
        # it may now compute differently.
        self._cache = {k: v for k, v in self._cache.items() if k < step_number}

    def remove_last_step(self):
        """Removes the last transformation step."""
        if self.steps:
            removed_step = self.steps.pop()
            # Remove column tracking for columns created by this step
            for col in removed_step.created_columns:
                self._column_tracking.pop(col, None)
            # Clear cache from this point forward
            self._cache = {k: v for k, v in self._cache.items() if k <= len(self.steps)}

    def clear_steps(self):
        """Removes all transformation steps."""
        self.steps.clear()
        self._column_tracking.clear()
        self._cache = {0: self.original_df}

    def refresh_source(self, new_df: pl.DataFrame):
        """Replace the original source dataframe (e.g. after re-reading a
        changed file) and invalidate all cached results, so the next apply()
        replays every step against the fresh data."""
        self.original_df = new_df
        self._cache = {0: new_df}


def substitute_parameters(text: str, parameters: Dict[str, Any]) -> str:
    """Replace {{param_name}} placeholders with their current value.

    Lets a SQL step (or any text-based step param) reference a project-level
    parameter by name instead of a hardcoded value, so the same recorded
    step is reusable across engagements — change the parameter once instead
    of editing every step/query that used the old value.
    """
    if not parameters or not text:
        return text
    for name, value in parameters.items():
        text = text.replace(f"{{{{{name}}}}}", str(value))
    return text


def parse_clipboard_text(text: str) -> pl.DataFrame:
    """Parse tab- or comma-separated clipboard text (e.g. a range copied
    from a spreadsheet) into a DataFrame, so users can paste a quick sample
    directly into a new dataset without saving a file first. Assumes the first row
    is a header, matching how CSV import already behaves."""
    import io

    text = text.strip()
    if not text:
        raise ValueError("Clipboard is empty.")

    first_line = text.split('\n', 1)[0]
    delimiter = '\t' if '\t' in first_line else ','

    try:
        return pl.read_csv(
            io.StringIO(text), separator=delimiter,
            truncate_ragged_lines=True, infer_schema_length=10000
        )
    except Exception:
        # Fall back to treating every column as text if type inference chokes
        return pl.read_csv(
            io.StringIO(text), separator=delimiter,
            truncate_ragged_lines=True, infer_schema_length=0
        )


def list_directory_as_dataframe(folder_path: str, recursive: bool = False, pattern: str = "*") -> pl.DataFrame:
    """List every file in a folder as a real dataset - name, path,
    extension, size, and modified/created timestamps. The classic
    "inventory the evidence folder" audit test:
    confirming exactly what files exist, when they were touched, and how
    big they are, as data you can filter/sort/join like anything else."""
    from pathlib import Path
    from datetime import datetime as _dt

    base = Path(folder_path)
    if not base.is_dir():
        raise ValueError(f"'{folder_path}' is not a folder.")

    paths = base.rglob(pattern) if recursive else base.glob(pattern)
    rows = []
    for p in paths:
        if not p.is_file():
            continue
        stat = p.stat()
        rows.append({
            "file_name": p.name,
            "file_path": str(p),
            "folder": str(p.parent),
            "extension": p.suffix.lower(),
            "size_bytes": stat.st_size,
            "modified_date": _dt.fromtimestamp(stat.st_mtime),
            "created_date": _dt.fromtimestamp(stat.st_ctime),
        })

    if not rows:
        return pl.DataFrame({
            "file_name": [], "file_path": [], "folder": [], "extension": [],
            "size_bytes": [], "modified_date": [], "created_date": [],
        })
    return pl.DataFrame(rows)


# ============================================================================
# LEGACY DATA PROCESSOR - All transformation methods
# ============================================================================

class LegacyDataProcessor:
    """Process and transform data using Polars for high performance"""

    def __init__(self, data_dir: str = None):
        """Initialize data processor with data directory"""
        if data_dir is None:
            from caatmaster.paths import data_dir as _data_dir
            data_dir = _data_dir()
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(exist_ok=True)

    # =========================================================================
    # FILE I/O METHODS
    # =========================================================================

    def read_file(self, file_path: str, sheet_name: str = None) -> pl.DataFrame:
        """Read a file with full accounting (see core.safe_import): every
        record is loaded or the read fails. Raises SafeImportError, carrying
        the full result (rejected rows with line numbers and reasons), when
        any record could not be loaded. The full result of the last read is
        kept in self.last_import."""
        from .safe_import import safe_read, SafeImportError
        result = safe_read(file_path, sheet_name)
        self.last_import = result
        if not result.passes():
            r = result.report
            first = result.rejects.head(3).to_dicts()
            where = "; ".join(f"line {x['line']}: {x['reason']}" for x in first)
            raise SafeImportError(f"{r.file_name}: {r.statement()}" + (f" ({where})" if where else ""), result)
        return self._trim_column_names(result.frame)

    @staticmethod
    def detect_text_file_format(file_path: str, sample_lines: int = 50) -> Dict[str, Any]:
        """Sniff whether a .txt/.dat file is delimited or fixed-width.
        Legacy/mainframe system exports are very often NOT real CSV -
        flat fixed-width extracts (or print-formatted reports with
        column-aligned whitespace) are common there, and pandas' read_fwf
        column-alignment inference handles that case well once a real
        delimiter can't be sniffed."""
        import csv as csv_module

        with open(file_path, 'r', encoding='utf-8', errors='replace') as f:
            lines = [f.readline() for _ in range(sample_lines)]
        lines = [l for l in lines if l.strip()]
        sample_text = "".join(lines)

        try:
            dialect = csv_module.Sniffer().sniff(sample_text, delimiters=",\t|;")
            return {"format": "delimited", "delimiter": dialect.delimiter}
        except csv_module.Error:
            return {"format": "fixed_width", "colspecs": "infer"}

    @staticmethod
    def read_fixed_width_file(file_path: str, colspecs="infer", column_names: List[str] = None) -> pl.DataFrame:
        """Parse a fixed-width text file (the classic legacy/mainframe
        report export) using pandas' column-alignment inference, then hand
        back a polars dataframe. Read entirely as text, same as a fresh
        CSV import, so downstream dtype casting works exactly the same way
        it does for any other import - fixed-width text carries no type
        information of its own."""
        import pandas as pd

        read_kwargs: Dict[str, Any] = {"dtype": str}
        read_kwargs["colspecs"] = colspecs if (isinstance(colspecs, list) and colspecs) else "infer"
        if column_names:
            read_kwargs["names"] = column_names
            read_kwargs["header"] = None
        pdf = pd.read_fwf(file_path, **read_kwargs)
        return pl.from_pandas(pdf)

    @staticmethod
    def _trim_column_names(df: pl.DataFrame) -> pl.DataFrame:
        """Strip leading/trailing whitespace from column names - a common
        real-world data-entry mistake (an Excel header typed with a
        trailing space) that's invisible to the eye but breaks any
        exact-name column reference downstream, including a SQL identifier
        a generated or hand-typed query can never reproduce since the
        extra whitespace was never visible to begin with."""
        existing = set(df.columns)
        seen = set()
        rename_map = {}
        for c in df.columns:
            if not isinstance(c, str) or c == c.strip():
                seen.add(c)
                continue
            trimmed = c.strip()
            # Skip if trimming would collide with a real column name or
            # another column's own trimmed name - leaving a rare ambiguous
            # pair with its original (still-usable) name beats crashing the
            # whole file load over a naming collision.
            if trimmed in existing or trimmed in seen:
                seen.add(c)
                continue
            rename_map[c] = trimmed
            seen.add(trimmed)
        return df.rename(rename_map) if rename_map else df

    def _read_file_impl(self, file_path: str, sheet_name: str = None) -> pl.DataFrame:
        """Read various file formats using Polars"""
        file_path_obj = Path(file_path)
        file_extension = file_path_obj.suffix.lower()

        if file_extension == '.csv':
            return pl.read_csv(file_path_obj)
        elif file_extension in ('.txt', '.dat'):
            # A plain .txt/.dat isn't necessarily real CSV - sniff for a
            # real delimiter first, and fall back to fixed-width column
            # inference (the classic legacy/mainframe report export) when
            # none can be found. A dialog-driven, reviewable version of
            # this same detection is also offered at upload time so a
            # column-width misdetection can be corrected before import.
            detection = self.detect_text_file_format(file_path)
            if detection["format"] == "delimited":
                return pl.read_csv(file_path_obj, separator=detection["delimiter"])
            return self.read_fixed_width_file(file_path)
        elif file_extension in ['.xlsx', '.xls']:
            import io
            # Read file into memory to avoid path-handling issues in lower-level engines
            with open(file_path, 'rb') as f:
                file_content = f.read()
            
            df = None
            try:
                # Try Polars with default engine first
                if sheet_name:
                    df = pl.read_excel(io.BytesIO(file_content), sheet_name=sheet_name)
                else:
                    df = pl.read_excel(io.BytesIO(file_content))
                
                if df is not None and len(df.columns) == 0:
                    df = None
            except Exception:
                df = None
            
            if df is None:
                import pandas as pd
                # Use xlrd for .xls files (xlrd 2+ doesn't support .xls)
                if file_extension == '.xls':
                    try:
                        import xlrd
                        # xlrd 1.x works directly with file path
                        wb = xlrd.open_workbook(file_path)
                        sheet_names = wb.sheet_names()

                        # Determine which sheet to read
                        if sheet_name and sheet_name in sheet_names:
                            sheet_idx = sheet_names.index(sheet_name)
                        else:
                            sheet_idx = 0

                        sheet = wb.sheet_by_index(sheet_idx)

                        # Convert xlrd sheet to pandas DataFrame
                        data = []
                        for row_idx in range(sheet.nrows):
                            row_data = []
                            for col_idx in range(sheet.ncols):
                                cell = sheet.cell(row_idx, col_idx)
                                cell_value = cell.value
                                # Convert xlrd cell types to Python types
                                if cell.ctype == xlrd.XL_CELL_EMPTY:
                                    cell_value = None
                                elif cell.ctype == xlrd.XL_CELL_NUMBER:
                                    # Convert to int if whole number, else keep as float
                                    if cell_value == int(cell_value):
                                        cell_value = int(cell_value)
                                    cell_value = str(cell_value)
                                elif cell.ctype == xlrd.XL_CELL_DATE:
                                    # Convert Excel date to Python datetime
                                    try:
                                        date_tuple = xlrd.xldate_as_tuple(cell_value, wb.datemode)
                                        cell_value = datetime.date(date_tuple[0], date_tuple[1], date_tuple[2]).isoformat()
                                    except:
                                        cell_value = str(cell_value)
                                elif cell.ctype == xlrd.XL_CELL_BOOLEAN:
                                    cell_value = bool(cell_value)
                                else:
                                    cell_value = str(cell_value) if cell_value else None
                                row_data.append(cell_value)
                            data.append(row_data)

                        # Get column names from first row if available
                        # Generate unique column names if first row has duplicates/empty values
                        if sheet.nrows > 0:
                            columns = data[0].copy()
                            # Check if columns are valid (unique, non-empty strings)
                            has_issues = False
                            seen = set()
                            for col in columns:
                                if not isinstance(col, str) or not col.strip() or col in seen:
                                    has_issues = True
                                    break
                                seen.add(col)

                            if has_issues or len(data) <= 1:
                                # Generate generic column names
                                columns = [f'Column_{i+1}' for i in range(sheet.ncols)]
                                df_pandas = pd.DataFrame(data, columns=columns)
                            else:
                                df_pandas = pd.DataFrame(data[1:], columns=columns)
                        else:
                            df_pandas = pd.DataFrame()
                    except Exception as e:
                        raise ValueError(f"Failed to read .xls file: {str(e)}")
                else:
                    # openpyxl for .xlsx
                    try:
                        df_pandas = pd.read_excel(
                            io.BytesIO(file_content),
                            sheet_name=sheet_name,
                            engine='openpyxl'
                        )
                    except Exception as e:
                        raise ValueError(f"Failed to read .xlsx file with openpyxl: {str(e)}")

                return pl.from_pandas(df_pandas)
            return df
        elif file_extension == '.json':
            return pl.read_json(file_path)
        elif file_extension == '.parquet':
            return pl.read_parquet(file_path)
        else:
            raise ValueError(f"Unsupported file format: {file_extension}")

    def read_file_raw(self, file_path: str, sheet_name: str = None) -> pl.DataFrame:
        """Read a file with NO header assumed — every row becomes data,
        columns get auto-generated names ('column_1', 'column_2', ...).
        Used by the Data Cleaning Wizard, which needs to see header rows,
        spanning/merged labels, and footer rows as data in order to detect
        them at all; the normal read_file() would already have silently
        mangled all of that by treating row 1 as a header."""
        file_path_obj = Path(file_path)
        file_extension = file_path_obj.suffix.lower()

        if file_extension == '.csv':
            return pl.read_csv(file_path_obj, has_header=False)
        elif file_extension in ['.xlsx', '.xls']:
            import io
            with open(file_path, 'rb') as f:
                file_content = f.read()
            if sheet_name:
                return pl.read_excel(io.BytesIO(file_content), sheet_name=sheet_name, has_header=False)
            return pl.read_excel(io.BytesIO(file_content), has_header=False)
        elif file_extension == '.parquet':
            df = pl.read_parquet(file_path_obj)
            return df.rename({c: f"column_{i+1}" for i, c in enumerate(df.columns)})
        else:
            raise ValueError(f"Unsupported file format for raw import: {file_extension}")

    def get_excel_sheets(self, file_path: str) -> List[str]:
        """Get list of available sheets in Excel file"""
        try:
            # Use xlrd for .xls files (xlrd 2+ doesn't support .xls)
            if file_path.endswith('.xls'):
                import xlrd
                wb = xlrd.open_workbook(file_path)
                return wb.sheet_names()
            else:
                # openpyxl for .xlsx files
                import pandas as pd
                import io
                with open(file_path, 'rb') as f:
                    file_content = f.read()
                excel_file = pd.ExcelFile(io.BytesIO(file_content), engine='openpyxl')
                return excel_file.sheet_names
        except Exception as e:
            raise ValueError(f"Error reading Excel file: {str(e)}")

    def save_dataset(self, df: pl.DataFrame, filename: str, format: str = 'parquet') -> str:
        """Save dataset to file"""
        file_path = self.data_dir / f"{filename}.{format}"

        if format == 'parquet':
            df.write_parquet(str(file_path))
        elif format == 'csv':
            df.write_csv(str(file_path))
        elif format == 'xlsx':
            import pandas as pd
            df_pandas = df.to_pandas()
            df_pandas.to_excel(str(file_path), index=False)
        else:
            raise ValueError(f"Unsupported export format: {format}")

        return str(file_path)

    # =========================================================================
    # DATA PROFILING
    # =========================================================================

    def profile_data(self, df: pl.DataFrame) -> List[Dict[str, Any]]:
        """Generate comprehensive data profile for each column"""
        profiles = []

        for column in df.columns:
            col_data = df[column]

            profile = {
                'column_name': column,
                'data_type': str(col_data.dtype),
                'null_count': col_data.null_count(),
                'unique_count': col_data.n_unique(),
                'min_value': None,
                'max_value': None,
                'mean_value': None,
                'std_dev': None
            }

            # Calculate numeric statistics if applicable
            if col_data.dtype in [pl.Float64, pl.Float32, pl.Int64, pl.Int32, pl.Int16, pl.Int8, pl.UInt64, pl.UInt32, pl.UInt16, pl.UInt8]:
                try:
                    profile['min_value'] = col_data.min()
                    profile['max_value'] = col_data.max()
                    profile['mean_value'] = col_data.mean()
                    profile['std_dev'] = col_data.std()
                except Exception:
                    pass

            profiles.append(profile)

        return profiles

    # =========================================================================
    # TEXT TRANSFORMATIONS
    # =========================================================================

    def text_uppercase(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Convert text to uppercase"""
        return df.with_columns(pl.col(column).str.to_uppercase().alias(f"{column}_upper"))

    def text_lowercase(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Convert text to lowercase"""
        return df.with_columns(pl.col(column).str.to_lowercase().alias(f"{column}_lower"))

    def text_titlecase(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Convert text to title case"""
        return df.with_columns(pl.col(column).str.to_titlecase().alias(f"{column}_title"))

    def text_trim(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Remove leading/trailing whitespace"""
        return df.with_columns(pl.col(column).str.strip_chars().alias(f"{column}_trimmed"))

    def text_extract_numbers(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Extract numbers from text"""
        return df.with_columns(
            pl.col(column).str.extract_all(r"\d+").list.join("").alias(f"{column}_numbers")
        )

    def text_extract_text(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Extract alphabetic text"""
        return df.with_columns(
            pl.col(column).str.replace_all(r"\d+", "", literal=True).str.strip_chars().alias(f"{column}_text")
        )

    def text_reverse(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Reverse text string"""
        return df.with_columns(
            pl.col(column).str.reverse().alias(f"{column}_reversed")
        )

    def text_length(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Get text length"""
        return df.with_columns(pl.col(column).str.len_bytes().alias(f"{column}_length"))

    def text_hash_md5(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Create MD5 hash"""
        return df.with_columns(
            pl.col(column).map_elements(
                lambda x: hashlib.md5(str(x).encode()).hexdigest() if x is not None else None,
                return_dtype=pl.Utf8
            ).alias(f"{column}_md5")
        )

    def text_soundex(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Create Soundex code"""
        def soundex(word):
            if not word:
                return "0000"
            word = word.upper()[:4]
            mapping = {"BFPV": "1", "CGJKQSXZ": "2", "DT": "3", "L": "4", "MN": "5", "R": "6"}
            result = [word[0]]
            prev = ""
            for char in word[1:]:
                for letters, code in mapping.items():
                    if char in letters and code != prev:
                        result.append(code)
                        prev = code
                        break
            return (''.join(result) + "000")[:4]

        return df.with_columns(
            pl.col(column).map_elements(soundex, return_dtype=pl.Utf8).alias(f"{column}_soundex")
        )

    # =========================================================================
    # MATH TRANSFORMATIONS
    # =========================================================================

    def math_round(self, df: pl.DataFrame, column: str, decimals: int = 2) -> pl.DataFrame:
        """Round numbers"""
        return df.with_columns(pl.col(column).round(decimals).alias(f"{column}_rounded"))

    def math_ceil(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Ceiling (round up)"""
        return df.with_columns(pl.col(column).ceil().alias(f"{column}_ceil"))

    def math_floor(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Floor (round down)"""
        return df.with_columns(pl.col(column).floor().alias(f"{column}_floor"))

    def math_abs(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Absolute value"""
        return df.with_columns(pl.col(column).abs().alias(f"{column}_abs"))

    def math_sqrt(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Square root"""
        return df.with_columns((pl.col(column) ** 0.5).alias(f"{column}_sqrt"))

    def math_square(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Square"""
        return df.with_columns((pl.col(column) ** 2).alias(f"{column}_sq"))

    def math_log(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Natural logarithm"""
        return df.with_columns(pl.col(column).log().alias(f"{column}_log"))

    def math_log10(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Base-10 logarithm"""
        return df.with_columns(pl.col(column).log10().alias(f"{column}_log10"))

    def math_exp(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Exponential (e^x)"""
        return df.with_columns(pl.col(column).exp().alias(f"{column}_exp"))

    # =========================================================================
    # DATE/TIME TRANSFORMATIONS
    # =========================================================================

    def datetime_year(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Extract year"""
        col = pl.col(column)
        if df[column].dtype == pl.Utf8:
            col = col.str.to_datetime().dt.year()
        else:
            col = col.dt.year()
        return df.with_columns(col.alias(f"{column}_year"))

    def datetime_month(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Extract month (1-12)"""
        col = pl.col(column)
        if df[column].dtype == pl.Utf8:
            col = col.str.to_datetime().dt.month()
        else:
            col = col.dt.month()
        return df.with_columns(col.alias(f"{column}_month"))

    def datetime_day(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Extract day of month"""
        col = pl.col(column)
        if df[column].dtype == pl.Utf8:
            col = col.str.to_datetime().dt.day()
        else:
            col = col.dt.day()
        return df.with_columns(col.alias(f"{column}_day"))

    def datetime_hour(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Extract hour"""
        col = pl.col(column)
        if df[column].dtype == pl.Utf8:
            col = col.str.to_datetime().dt.hour()
        else:
            col = col.dt.hour()
        return df.with_columns(col.alias(f"{column}_hour"))

    def datetime_minute(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Extract minute"""
        col = pl.col(column)
        if df[column].dtype == pl.Utf8:
            col = col.str.to_datetime().dt.minute()
        else:
            col = col.dt.minute()
        return df.with_columns(col.alias(f"{column}_minute"))

    def datetime_second(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Extract second"""
        col = pl.col(column)
        if df[column].dtype == pl.Utf8:
            col = col.str.to_datetime().dt.second()
        else:
            col = col.dt.second()
        return df.with_columns(col.alias(f"{column}_second"))

    def datetime_weekday(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Extract weekday (0=Monday, 6=Sunday)"""
        col = pl.col(column)
        if df[column].dtype == pl.Utf8:
            col = col.str.to_datetime().dt.weekday()
        else:
            col = col.dt.weekday()
        return df.with_columns(col.alias(f"{column}_weekday"))

    def datetime_quarter(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Extract quarter (1-4)"""
        col = pl.col(column)
        if df[column].dtype == pl.Utf8:
            col = col.str.to_datetime().dt.quarter()
        else:
            col = col.dt.quarter()
        return df.with_columns(col.alias(f"{column}_quarter"))

    def datetime_age_days(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Calculate age in days from today"""
        today = datetime.now()
        if df[column].dtype == pl.Utf8:
            dates = df[column].str.to_datetime()
        else:
            dates = df[column]
        return df.with_columns(
            (pl.lit(today).cast(pl.Datetime()) - dates.cast(pl.Datetime())).dt.total_days().abs().alias(f"{column}_age_days")
        )

    def datetime_age_years(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Calculate age in years from today"""
        days = self.datetime_age_days(df, column)[f"{column}_age_days"]
        return df.with_columns((days / 365.25).cast(pl.Int64).alias(f"{column}_age_years"))

    def datetime_is_weekend(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Check if date is weekend"""
        col = pl.col(column)
        if df[column].dtype == pl.Utf8:
            weekday = col.str.to_datetime().dt.weekday()
        else:
            weekday = col.dt.weekday()
        return df.with_columns(((weekday == 6) | (weekday == 7)).alias(f"{column}_is_weekend"))

    def datetime_is_leap_year(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Check if year is leap year"""
        col = pl.col(column)
        if df[column].dtype == pl.Utf8:
            year = col.str.to_datetime().dt.year()
        else:
            year = col.dt.year()
        return df.with_columns(((year % 4 == 0) & ((year % 100 != 0) | (year % 400 == 0))).alias(f"{column}_is_leap_year"))

    def datetime_days_in_month(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Get days in month using native polars method"""
        col = pl.col(column)
        if df[column].dtype == pl.Utf8:
            dates = col.str.to_datetime()
        else:
            dates = col
        return df.with_columns(
            dates.dt.days_in_month().alias(f"{column}_days_in_month")
        )

    # =========================================================================
    # STATISTICAL TRANSFORMATIONS
    # =========================================================================

    def stat_zscore(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Calculate z-score"""
        col = pl.col(column)
        mean = df[column].mean()
        std = df[column].std()
        if std == 0:
            std = 1
        return df.with_columns(((col - mean) / std).alias(f"{column}_zscore"))

    def stat_percent_rank(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Calculate percent rank"""
        return df.with_columns(pl.col(column).rank("average", pct=True).alias(f"{column}_pct_rank"))

    def stat_rank(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Calculate rank"""
        return df.with_columns(pl.col(column).rank("average").alias(f"{column}_rank"))

    # =========================================================================
    # COLUMN OPERATIONS
    # =========================================================================

    def rename_column(self, df: pl.DataFrame, old_name: str, new_name: str) -> pl.DataFrame:
        """Rename column"""
        return df.rename({old_name: new_name})

    # =========================================================================
    # SPLIT OPERATIONS
    # =========================================================================

    def split_text(self, df: pl.DataFrame, column: str, delimiter: str) -> pl.DataFrame:
        """Split text by delimiter"""
        return df.with_columns(
            pl.col(column).str.split(delimiter).list.to_struct(
                fields=[f"{column}_part{i}" for i in range(2)]
            )
        ).unnest(column)

    # =========================================================================
    # PIVOT/UNPIVOT OPERATIONS
    # =========================================================================

    def pivot_table(self, df: pl.DataFrame, index: str, columns: str, values: str, aggregate: str = 'sum') -> pl.DataFrame:
        """Create pivot table"""
        agg_map = {
            'sum': 'sum', 'mean': 'mean', 'min': 'min', 'max': 'max', 'count': 'count', 'first': 'first', 'last': 'last'
        }
        agg_func = agg_map.get(aggregate, 'first')
        return df.pivot(values=values, index=index, columns=columns, aggregate_function=agg_func)

    def unpivot_table(self, df: pl.DataFrame, id_vars: List[str], value_vars: List[str] = None, var_name: str = "variable", value_name: str = "value") -> pl.DataFrame:
        """Unpivot/melt table"""
        if value_vars is None:
            value_vars = [c for c in df.columns if c not in id_vars]
        return df.melt(id_vars=id_vars, value_vars=value_vars, variable_name=var_name, value_name=value_name)

    # =========================================================================
    # ML OPERATIONS (Simplified implementations)
    # =========================================================================

    def ml_anomaly_iforest(self, df: pl.DataFrame, column: str, contamination: float = 0.1,
                            n_estimators: int = 100, max_samples="auto") -> pl.DataFrame:
        """Anomaly detection using scikit-learn's real Isolation Forest.
        This class's copy is unreachable via the live Transform dispatch
        (see DataProcessor.ml_anomaly_iforest, which the pipeline actually
        calls), but kept in sync with it so no dead heuristic-based
        implementation is left lying around under the same method name."""
        from sklearn.ensemble import IsolationForest
        col_data = df[column].to_numpy().reshape(-1, 1)
        model = IsolationForest(contamination=contamination, n_estimators=n_estimators,
                                 max_samples=max_samples, random_state=42)
        predictions = model.fit_predict(col_data)
        scores = -model.score_samples(col_data)

        return df.with_columns([
            pl.Series(name=f"{column}_is_anomaly", values=(predictions == -1)),
            pl.Series(name=f"{column}_anomaly_score", values=scores)
        ])

    def ml_anomaly_zscore(self, df: pl.DataFrame, column: str, threshold: float = 3.0,
                           direction: str = "both") -> pl.DataFrame:
        """Anomaly detection using Z-score. Kept in sync with
        DataProcessor.ml_anomaly_zscore's direction parameter - see there
        for why it exists."""
        col = pl.col(column)
        mean = df[column].mean()
        std = df[column].std()
        if std == 0:
            std = 1
        zscore = (col - mean) / std
        if direction == "above":
            is_outlier = zscore > threshold
        elif direction == "below":
            is_outlier = zscore < -threshold
        else:
            is_outlier = zscore.abs() > threshold
        return df.with_columns([
            zscore.alias(f"{column}_zscore"),
            is_outlier.alias(f"{column}_is_outlier")
        ])

    def ml_anomaly_iqr(self, df: pl.DataFrame, column: str, multiplier: float = 1.5) -> pl.DataFrame:
        """Anomaly detection using IQR"""
        Q1 = df[column].quantile(0.25)
        Q3 = df[column].quantile(0.75)
        IQR = Q3 - Q1
        lower_bound = Q1 - multiplier * IQR
        upper_bound = Q3 + multiplier * IQR
        return df.with_columns([
            (pl.col(column) < lower_bound).alias(f"{column}_is_outlier"),
            (pl.col(column) - (Q3 + Q1) / 2).abs().alias(f"{column}_iqr_distance")
        ])

    def ml_anomaly_lof(self, df: pl.DataFrame, column: str, n_neighbors: int = 20,
                        contamination: float = 0.1) -> pl.DataFrame:
        """Local Outlier Factor via scikit-learn's real, density-based
        algorithm. This class's copy is unreachable via the live Transform
        dispatch (see DataProcessor.ml_anomaly_lof, which the pipeline
        actually calls), but kept in sync with it so no dead heuristic-based
        implementation is left lying around under the same method name."""
        from sklearn.neighbors import LocalOutlierFactor
        col_data = df[column].to_numpy().reshape(-1, 1)
        n = len(col_data)
        if n < 2:
            return df.with_columns([
                pl.lit(False).alias(f"{column}_is_outlier"),
                pl.lit(None, dtype=pl.Float64).alias(f"{column}_lof_score"),
            ])

        k = max(1, min(n_neighbors, n - 1))
        model = LocalOutlierFactor(n_neighbors=k, contamination=contamination)
        predictions = model.fit_predict(col_data)
        scores = -model.negative_outlier_factor_

        return df.with_columns([
            pl.Series(name=f"{column}_is_outlier", values=(predictions == -1)),
            pl.Series(name=f"{column}_lof_score", values=scores)
        ])

    def ml_outlier(self, df: pl.DataFrame, column: str, method: str = 'iqr') -> pl.DataFrame:
        """General outlier detection"""
        if method == 'zscore':
            return self.ml_anomaly_zscore(df, column)
        else:
            return self.ml_anomaly_iqr(df, column)

    def ml_cluster(self, df: pl.DataFrame, columns: List[str], n_clusters: int = 3) -> pl.DataFrame:
        """K-Means clustering - simplified"""
        data = df.select(columns).to_numpy()
        means = np.mean(data, axis=0)
        stds = np.std(data, axis=0)
        if np.any(stds == 0):
            stds[stds == 0] = 1
        normalized = (data - means) / stds

        # Simple k-means simulation using random initial centers
        np.random.seed(42)
        centers = normalized[np.random.choice(len(normalized), n_clusters, replace=False)]

        distances = np.zeros((len(normalized), n_clusters))
        for i in range(n_clusters):
            distances[:, i] = np.linalg.norm(normalized - centers[i], axis=1)
        labels = np.argmin(distances, axis=1)

        return df.with_columns(pl.Series(name="cluster", values=labels))

    # =========================================================================
    # AUDIT OPERATIONS
    # =========================================================================

    def audit_benford_law(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Benford's Law analysis"""
        # Get first digit
        first_digit = df[column].cast(pl.Utf8).str.slice(0, 1)

        # Expected Benford distribution
        benford_expected = {
            '1': 0.301, '2': 0.176, '3': 0.125, '4': 0.097, '5': 0.079,
            '6': 0.067, '7': 0.058, '8': 0.051, '9': 0.046
        }

        # Calculate actual distribution
        total = len(df)
        digit_counts = first_digit.value_counts().to_dict()

        # Calculate deviation for each row
        def calc_deviation(val):
            if val is None or str(val) == '0':
                return 0
            first = str(val)[0]
            expected = benford_expected.get(first, 0.05)
            actual = digit_counts.get(first, 0) / total if first in digit_counts else 0
            return abs(expected - actual)

        return df.with_columns([
            pl.col(column).map_elements(calc_deviation, return_dtype=pl.Float64).alias(f"{column}_benford_deviation"),
            pl.col(column).map_elements(
                lambda x: calc_deviation(x) > 0.1,
                return_dtype=pl.Boolean
            ).alias(f"{column}_is_suspicious")
        ])

    # =========================================================================
    # AI OPERATIONS (Simplified placeholders)
    # =========================================================================

    def ai_explain(self, df: pl.DataFrame, column: str, style: str = 'concise') -> pl.DataFrame:
        """AI explanation - placeholder"""
        # In production, this would call OpenAI/Anthropic API
        return df.with_columns(
            pl.lit(f"AI analysis of {column}").alias(f"{column}_ai_explanation")
        )

    def ai_sentiment(self, df: pl.DataFrame, column: str) -> pl.DataFrame:
        """Sentiment analysis - placeholder"""
        # Simplified sentiment based on keywords
        positive_words = ['good', 'great', 'excellent', 'amazing', 'love', 'best', 'happy']
        negative_words = ['bad', 'poor', 'terrible', 'awful', 'hate', 'worst', 'sad']

        def simple_sentiment(text):
            if text is None:
                return 0.0, "Neutral"
            text_lower = str(text).lower()
            pos_count = sum(1 for w in positive_words if w in text_lower)
            neg_count = sum(1 for w in negative_words if w in text_lower)
            score = (pos_count - neg_count) / max(pos_count + neg_count, 1)
            if score > 0:
                label = "Positive"
            elif score < 0:
                label = "Negative"
            else:
                label = "Neutral"
            return score, label

        scores = []
        labels = []
        for val in df[column]:
            score, label = simple_sentiment(val)
            scores.append(score)
            labels.append(label)

        return df.with_columns([
            pl.Series(name=f"{column}_sentiment_score", values=scores),
            pl.Series(name=f"{column}_sentiment_label", values=labels)
        ])

    def ai_extract(self, df: pl.DataFrame, column: str, entity_type: str) -> pl.DataFrame:
        """Entity extraction - placeholder"""
        patterns = {
            'email': r'[\w\.-]+@[\w\.-]+',
            'phone': r'\d{3}-\d{3}-\d{4}|\d{10}',
            'date': r'\d{1,2}/\d{1,2}/\d{2,4}|\d{4}-\d{2}-\d{2}',
            'money': r'\$[\d,]+(?:\.\d{2})?|[\d,]+(?:\.\d{2})?\s*(?:USD|EUR|GBP)'
        }
        pattern = patterns.get(entity_type, r'.+')
        return df.with_columns(
            pl.col(column).str.extract_all(pattern).list.join(", ").alias(f"{column}_extracted")
        )

    def ai_pattern_learn(self, df: pl.DataFrame, column: str, output_column: str) -> pl.DataFrame:
        """Pattern learning (flash fill) - placeholder"""
        # In production, this would learn from examples and apply
        return df.with_columns(pl.col(column).alias(output_column))

    # =========================================================================
    # FILTER OPERATIONS
    # =========================================================================

    def filter_data(self, df: pl.DataFrame, filters: Dict[str, Any]) -> pl.DataFrame:
        """Apply filters to DataFrame"""
        filtered_df = df

        for column, condition in filters.items():
            if column in df.columns:
                if isinstance(condition, dict):
                    if 'min' in condition and 'max' in condition:
                        filtered_df = filtered_df.filter(
                            (pl.col(column) >= condition['min']) &
                            (pl.col(column) <= condition['max'])
                        )
                    elif 'equals' in condition:
                        filtered_df = filtered_df.filter(pl.col(column) == condition['equals'])
                    elif 'contains' in condition:
                        filtered_df = filtered_df.filter(pl.col(column).str.contains(condition['contains']))
                    elif 'in' in condition:
                        filtered_df = filtered_df.filter(pl.col(column).is_in(condition['in']))
                else:
                    filtered_df = filtered_df.filter(pl.col(column) == condition)

        return filtered_df

    # =========================================================================
    # SAMPLE OPERATIONS
    # =========================================================================

    def sample_data(self, df: pl.DataFrame, method: str = "random", size: int = 1000, **kwargs) -> pl.DataFrame:
        """Sample data using various methods"""
        n_rows = len(df)
        if n_rows == 0:
            return df

        if method == "random":
            return df.sample(n=min(size, n_rows))
        elif method == "systematic":
            interval = max(1, n_rows // size)
            return df[::interval].head(size)
        elif method == "top":
            return df.head(size)
        elif method == "bottom":
            return df.tail(size)
        else:
            raise ValueError(f"Unknown sampling method: {method}")

    # =========================================================================
    # LEGACY TRANSFORMATION METHODS
    # =========================================================================

    def lowercase(self, df: pl.DataFrame, column: str, new_column: str = None) -> pl.DataFrame:
        """Convert text to lowercase"""
        target_col = new_column or f"{column}_lower"
        return df.with_columns(pl.col(column).str.to_lowercase().alias(target_col))

    def trim(self, df: pl.DataFrame, column: str, new_column: str = None) -> pl.DataFrame:
        """Remove leading/trailing whitespace"""
        target_col = new_column or f"{column}_trimmed"
        return df.with_columns(pl.col(column).str.strip_chars().alias(target_col))

    def capitalize(self, df: pl.DataFrame, column: str, new_column: str = None) -> pl.DataFrame:
        """Convert to title case"""
        target_col = new_column or f"{column}_title"
        return df.with_columns(pl.col(column).str.to_titlecase().alias(target_col))

    def round_values(self, df: pl.DataFrame, column: str, decimals: int, new_column: str = None) -> pl.DataFrame:
        """Round numeric values"""
        target_col = new_column or f"{column}_rounded"
        return df.with_columns(pl.col(column).round(decimals).alias(target_col))

    def absolute(self, df: pl.DataFrame, column: str, new_column: str = None) -> pl.DataFrame:
        """Absolute value"""
        target_col = new_column or f"{column}_abs"
        return df.with_columns(pl.col(column).abs().alias(target_col))

    def log_transform(self, df: pl.DataFrame, column: str, new_column: str = None) -> pl.DataFrame:
        """Log transform"""
        target_col = new_column or f"{column}_log"
        return df.with_columns(pl.col(column).log().alias(target_col))

    def split_column(self, df: pl.DataFrame, column: str, delimiter: str, max_split: int = 0) -> pl.DataFrame:
        """Split column into multiple parts"""
        if max_split > 0:
            fields = [f"{column}_part_{i}" for i in range(max_split + 1)]
        else:
            fields = [f"{column}_part_{i}" for i in range(10)]

        return df.with_columns(
            pl.col(column).str.split(delimiter).list.to_struct(fields=fields)
        ).unnest(column)

    def replace_values(self, df: pl.DataFrame, column: str, old_value: Any, new_value: Any) -> pl.DataFrame:
        """Replace values in column.

        This class's copy is unreachable via the live Transform dispatch
        (see DataProcessor.replace_values, which the pipeline actually
        calls) and had never worked at all - `column` was referenced
        without ever being a parameter of this method, so any call would
        have raised NameError immediately. Given a real signature here so
        a future caller gets a working method instead of the same
        instant crash."""
        return df.with_columns(
            pl.when(pl.col(column) == old_value)
            .then(new_value)
            .otherwise(pl.col(column))
            .alias(column)
        )

    def cast_column(self, df: pl.DataFrame, column: str, new_type: str) -> pl.DataFrame:
        """Change column data type"""
        type_mapping = {
            'string': pl.Utf8, 'str': pl.Utf8, 'int': pl.Int64,
            'integer': pl.Int64, 'float': pl.Float64, 'double': pl.Float64,
            'bool': pl.Boolean, 'boolean': pl.Boolean, 'date': pl.Date, 'datetime': pl.Datetime,
        }

        if new_type not in type_mapping:
            raise ValueError(f"Unsupported type: {new_type}")

        return df.with_columns(pl.col(column).cast(type_mapping[new_type], strict=False))

    def filter_column(self, df: pl.DataFrame, column: str, operator: str, value: Any) -> pl.DataFrame:
        """Filter rows based on column value"""
        if operator == '==':
            return df.filter(pl.col(column) == value)
        elif operator == '!=':
            return df.filter(pl.col(column) != value)
        elif operator == '>':
            return df.filter(pl.col(column) > value)
        elif operator == '>=':
            return df.filter(pl.col(column) >= value)
        elif operator == '<':
            return df.filter(pl.col(column) < value)
        elif operator == '<=':
            return df.filter(pl.col(column) <= value)
        elif operator == 'contains':
            return df.filter(pl.col(column).str.contains(str(value)))
        elif operator == 'starts_with':
            return df.filter(pl.col(column).str.starts_with(str(value)))
        elif operator == 'ends_with':
            return df.filter(pl.col(column).str.ends_with(str(value)))
        elif operator == 'is_null':
            return df.filter(blank_expr(pl.col(column)))
        elif operator == 'is_not_null':
            return df.filter(~blank_expr(pl.col(column)))
        elif operator == 'in':
            return df.filter(pl.col(column).is_in(value))
        else:
            raise ValueError(f"Unsupported operator: {operator}")

    def aggregate(self, df: pl.DataFrame, group_by: List[str], aggregations: Dict[str, str]) -> pl.DataFrame:
        """Aggregate data"""
        agg_exprs = []
        for column, agg_func in aggregations.items():
            if agg_func == 'sum':
                agg_exprs.append(pl.col(column).sum())
            elif agg_func == 'mean':
                agg_exprs.append(pl.col(column).mean())
            elif agg_func == 'avg':
                agg_exprs.append(pl.col(column).mean())
            elif agg_func == 'count':
                agg_exprs.append(pl.col(column).count())
            elif agg_func == 'min':
                agg_exprs.append(pl.col(column).min())
            elif agg_func == 'max':
                agg_exprs.append(pl.col(column).max())
            elif agg_func == 'first':
                agg_exprs.append(pl.col(column).first())
            elif agg_func == 'last':
                agg_exprs.append(pl.col(column).last())
            elif agg_func == 'n_unique':
                agg_exprs.append(pl.col(column).n_unique())

        return df.group_by(group_by, maintain_order=True).agg(aggregations)

    def sort_data(self, df: pl.DataFrame, columns: List[str], descending: List[bool] = None) -> pl.DataFrame:
        """Sort data by columns"""
        if descending is None:
            descending = [False] * len(columns)
        return df.sort(columns, descending=descending)

    def select_columns(self, df: pl.DataFrame, columns: List[str]) -> pl.DataFrame:
        """Select specific columns"""
        return df.select(columns)

    def drop_columns(self, df: pl.DataFrame, columns: List[str]) -> pl.DataFrame:
        """Drop columns"""
        return df.drop(columns)

    def add_column(self, df: pl.DataFrame, column_name: str, expression: str) -> pl.DataFrame:
        """Add a computed column"""
        try:
            expr = eval(expression)
            return df.with_columns(expr.alias(column_name))
        except Exception as e:
            raise ValueError(f"Invalid expression: {e}")

    def join_dataframes(self, df1: pl.DataFrame, df2: pl.DataFrame, on: List[str], how: str = 'inner') -> pl.DataFrame:
        """Join two dataframes"""
        return df1.join(df2, on=on, how=how)

    def pivot_table_legacy(self, df: pl.DataFrame, index: List[str], columns: str, values: str, aggregate: str = 'first') -> pl.DataFrame:
        """Create pivot table"""
        return df.pivot(values=values, index=index, columns=columns, aggregate_function=aggregate)

    # =========================================================================
    # TABLE STRUCTURE OPERATIONS
    # =========================================================================

    def promote_row_as_header(self, df: pl.DataFrame, row_index: int = 0) -> pl.DataFrame:
        """
        Promote a specific row to become the column headers.

        Args:
            df: Input DataFrame
            row_index: The 0-based index of the row to use as headers

        Returns:
            DataFrame with the specified row as column names
        """
        if row_index >= len(df):
            raise ValueError(f"Row index {row_index} is out of range (dataframe has {len(df)} rows)")

        # Get the row to use as header
        row = df.row(row_index)
        new_headers = []
        seen = {}
        for i, h in enumerate(row):
            h_str = str(h).strip() if h is not None else f"col_{i}"
            # Handle duplicates by appending a suffix
            if h_str in seen:
                seen[h_str] += 1
                h_str = f"{h_str}_{seen[h_str]}"
            else:
                seen[h_str] = 0
            new_headers.append(h_str)

        # Remove the header row and return with new column names
        return df[row_index+1:].rename(dict(zip(df.columns, new_headers)))

    def remove_rows(self, df: pl.DataFrame, row_indices: List[int], remove: bool = True) -> pl.DataFrame:
        """
        Remove or keep specific rows by index.

        Args:
            df: Input DataFrame
            row_indices: List of row indices to remove or keep
            remove: If True, remove the specified rows. If False, keep only the specified rows.

        Returns:
            DataFrame with rows removed or filtered
        """
        if not row_indices:
            return df

        # Convert to set for fast lookup
        indices_set = set(row_indices)

        # Get all valid indices
        all_indices = set(range(len(df)))

        if remove:
            # Remove specified indices
            keep_indices = all_indices - indices_set
        else:
            # Keep only specified indices
            keep_indices = indices_set

        # Filter dataframe
        if not keep_indices:
            return df.clear()

        # Use lazy evaluation for better performance
        return df.filter(pl.int_range(0, len(df)).is_in(list(keep_indices)))

    def filter_rows_by_value(self, df: pl.DataFrame, column: str, operator: str, value: Any) -> pl.DataFrame:
        """
        Filter rows based on a column value.

        Args:
            df: Input DataFrame
            column: Column to filter on
            operator: One of '==', '!=', '>', '<', '>=', '<=', 'contains', 'starts_with', 'ends_with'
            value: Value to compare against

        Returns:
            Filtered DataFrame
        """
        if column not in df.columns:
            raise ValueError(f"Column '{column}' not found in dataframe")

        col = pl.col(column)

        # Handle different operators
        if operator == "==":
            expr = col == value
        elif operator == "!=":
            expr = col != value
        elif operator == ">":
            expr = col > value
        elif operator == "<":
            expr = col < value
        elif operator == ">=":
            expr = col >= value
        elif operator == "<=":
            expr = col <= value
        elif operator == "contains":
            expr = col.str.contains(value, literal=False)
        elif operator == "starts_with":
            expr = col.str.starts_with(value)
        elif operator == "ends_with":
            expr = col.str.ends_with(value)
        elif operator == "is_null":
            expr = blank_expr(col)
        elif operator == "is_not_null":
            expr = ~blank_expr(col)
        else:
            raise ValueError(f"Unknown operator: {operator}")

        return df.filter(expr)
