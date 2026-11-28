"""Dynamic per-simulation entity schemas, observation lenses, and scoped conditional rules."""

from __future__ import annotations

import ast
import copy
import math
import re
from typing import Any

_SAFE_ATTR_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,47}$")
_SAFE_RULE_TARGET_RE = re.compile(
    r"^([A-Za-z][A-Za-z0-9_]{0,39})(?:\.([A-Za-z][A-Za-z0-9_]{0,47}))?$"
)
_IF_THEN_RE = re.compile(
    r"^\s*if\s+(.+?)\s+then\s+(.+?)(?:\s+else\s+(.+))?\s*$",
    re.IGNORECASE | re.DOTALL,
)
_INLINE_ASSIGN_RE = re.compile(
    r"^\s*([A-Za-z][A-Za-z0-9_]{0,39}(?:\.[A-Za-z][A-Za-z0-9_]{0,47})?)\s*([+\-*/]?=)(?!=)\s*(.+?)\s*$"
)
_DOTTED_REF_RE = re.compile(
    r"(?<![A-Za-z0-9_.])([A-Za-z][A-Za-z0-9_]{0,39})\.([A-Za-z][A-Za-z0-9_]{0,47})(?![A-Za-z0-9_.])"
)
_STRING_OR_CODE_RE = re.compile(r"""('(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*")""")

TOP_LEVEL_NUMERIC_ATTRS = {"x", "y", "z", "vx", "vy", "vz", "mass", "charge", "scale", "rotation_y"}
TOP_LEVEL_TEXT_ATTRS = {"label", "color", "parent_id", "asset_id", "model_url", "sprite_url", "texture_url", "asset"}
RESERVED_SCHEMA_NAMES = {"id", "kind", "state"}

_SAFE_MATH_FUNCS: dict[str, Any] = {
    "abs": abs,
    "min": min,
    "max": max,
    "round": round,
    "int": int,
    "float": float,
    "str": str,
    "bool": bool,
    "len": len,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "sqrt": math.sqrt,
    "exp": math.exp,
    "log": lambda x: math.log(max(1e-9, float(x))),
    "clamp": lambda x, lo, hi: max(lo, min(hi, x)),
}

_ALLOWED_AST_NODES = (
    ast.Expression,
    ast.BinOp,
    ast.UnaryOp,
    ast.BoolOp,
    ast.Compare,
    ast.IfExp,
    ast.Call,
    ast.Name,
    ast.Load,
    ast.Constant,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.FloorDiv,
    ast.Mod,
    ast.Pow,
    ast.UAdd,
    ast.USub,
    ast.Not,
    ast.And,
    ast.Or,
    ast.Eq,
    ast.NotEq,
    ast.Lt,
    ast.LtE,
    ast.Gt,
    ast.GtE,
    ast.In,
    ast.NotIn,
    ast.List,
    ast.Tuple,
)

MAX_RULE_EXPR_LEN = 240
MAX_RULE_STR_LEN = 120


def sanitize_attr_name(raw: Any) -> str:
    """Validate and normalize a public attribute name used by schemas and rules."""
    name = str(raw or "").strip().replace("-", "_").replace(" ", "_")
    if not name or name.startswith("_") or not _SAFE_ATTR_NAME_RE.match(name):
        raise ValueError(f"Invalid attribute name: {raw!r}")
    return name


def sanitize_kind_name(raw: Any, default: str = "entity") -> str:
    """Clean an entity kind display name without restricting domain vocabulary."""
    text = re.sub(r"\s+", " ", str(raw or "").strip())[:40]
    return text or default


def normalize_kind_key(raw: Any) -> str:
    """Canonical lowercase key used for case-insensitive entity schema matching."""
    return re.sub(r"[\s-]+", "_", sanitize_kind_name(raw).lower())


def compile_safe_rule_expr(expr: str) -> Any:
    """Validate and compile a side-effect-free math, text, or boolean rule expression."""
    cleaned = (expr or "").strip()[:MAX_RULE_EXPR_LEN]
    if not cleaned:
        raise ValueError("Rule expression cannot be empty.")
    tree = ast.parse(cleaned, mode="eval")
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_AST_NODES):
            raise ValueError(f"Disallowed syntax in rule expression: {type(node).__name__}")
        if isinstance(node, ast.Name) and node.id.startswith("_"):
            raise ValueError("Private identifiers are not allowed in rules.")
        if isinstance(node, ast.Call) and (
            not isinstance(node.func, ast.Name) or node.func.id not in _SAFE_MATH_FUNCS
        ):
            raise ValueError("Only built-in safe helper functions are allowed in rules.")
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and len(node.value) > MAX_RULE_STR_LEN
        ):
            raise ValueError("String literal exceeds maximum length in rule.")
    return compile(tree, "<sim_rule>", "eval")


def eval_safe_rule_value(compiled: Any, env_vars: dict[str, Any]) -> float | bool | str | None:
    """Evaluate a pre-compiled rule expression safely against numeric, bool, or text state."""
    scope: dict[str, Any] = {"__builtins__": {}, **_SAFE_MATH_FUNCS, **env_vars}
    try:
        val = eval(compiled, scope, {})
    except Exception:
        return None
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        fval = float(val)
        return fval if math.isfinite(fval) else None
    if isinstance(val, str):
        return val[:MAX_RULE_STR_LEN]
    return None


def eval_safe_rule(compiled: Any, env_vars: dict[str, Any]) -> float | None:
    """Evaluate a pre-compiled numeric rule expression, returning float | None."""
    val = eval_safe_rule_value(compiled, env_vars)
    if isinstance(val, (int, float, bool)):
        fval = float(val)
        return fval if math.isfinite(fval) else None
    return None


def _normalize_applies_to(raw: Any) -> list[str]:
    if raw is None:
        return []
    items = raw if isinstance(raw, list) else [raw]
    out: list[str] = []
    for item in items[:24]:
        cleaned = str(item or "").strip()
        if not cleaned or cleaned in ("*", "all", "ALL"):
            return []
        if cleaned not in out:
            out.append(cleaned[:40])
    return out


def _rewrite_safe_dotted_refs(expr: str) -> str:
    """Translate safe ``scope.attr``, ``env.attr``, and ``parent.attr`` outside string literals."""
    if not expr or "." not in expr:
        return expr

    def _replace_segment(seg: str) -> str:
        def _sub(match: re.Match[str]) -> str:
            base, attr = match.group(1), match.group(2)
            base_low = base.lower()
            if base_low == "env":
                return f"env__{attr}"
            if base_low == "parent":
                return f"parent_{attr}"
            return f"scope__{sanitize_scope_id(base)}__{attr}"

        return _DOTTED_REF_RE.sub(_sub, seg)

    parts = _STRING_OR_CODE_RE.split(expr)
    return "".join(part if i % 2 == 1 else _replace_segment(part) for i, part in enumerate(parts))


def _parse_rule_target(raw_target: str, explicit_scope: Any = None) -> tuple[str | None, str]:
    """Parse optional dotted ``scope.attr`` target and explicit ``scope`` hint."""
    cleaned = (raw_target or "").strip()
    target_scope: str | None = None
    if explicit_scope is not None and str(explicit_scope).strip():
        esc = str(explicit_scope).strip().lower()
        target_scope = "env" if esc in ("env", "environment", "world") else sanitize_scope_id(esc)

    m = _SAFE_RULE_TARGET_RE.match(cleaned)
    if m and m.group(2):
        base = m.group(1).strip().lower()
        attr = sanitize_attr_name(m.group(2))
        if target_scope is None:
            target_scope = "env" if base in ("env", "environment", "world") else sanitize_scope_id(base)
        return target_scope, attr

    return target_scope, sanitize_attr_name(cleaned)


def _format_target_ref(target_scope: str | None, target_attr: str) -> str:
    if target_scope == "env":
        return f"env__{target_attr}"
    if target_scope:
        return f"scope__{target_scope}__{target_attr}"
    return target_attr


def _split_inline_assignment(
    clause: str, explicit_scope: Any = None
) -> tuple[str | None, str, str] | None:
    """Split ``lhs [= | += | -= | *= | /=] rhs`` into ``(scope, target, expanded_rhs)``."""
    m = _INLINE_ASSIGN_RE.match(clause)
    if not m:
        return None
    lhs_raw, op, rhs_raw = m.group(1).strip(), m.group(2), m.group(3).strip()
    t_scope, t_attr = _parse_rule_target(lhs_raw, explicit_scope)
    if op == "=":
        return t_scope, t_attr, rhs_raw
    lhs_ref = _format_target_ref(t_scope, t_attr)
    arith_op = op[0]
    return t_scope, t_attr, f"({lhs_ref}) {arith_op} ({rhs_raw})"


def parse_and_compile_rule(
    *,
    target_attr: str | None,
    expr: str,
    when: str | None = None,
    applies_to: Any = None,
    target_scope: Any = None,
    in_scope: Any = None,
    label: str = "",
    rule_id: str | None = None,
) -> dict[str, Any]:
    """Parse optional `if ... then ... [else ...]` & scope/env sugar and compile rule ASTs."""
    raw_expr = (expr or "").strip()[:MAX_RULE_EXPR_LEN]
    raw_when = (when or "").strip()[:MAX_RULE_EXPR_LEN]
    resolved_target = (target_attr or "").strip()
    resolved_scope: str | None = None
    if target_scope is not None and str(target_scope).strip():
        esc = str(target_scope).strip().lower()
        resolved_scope = "env" if esc in ("env", "environment", "world") else sanitize_scope_id(esc)

    m_if = _IF_THEN_RE.match(raw_expr)
    if m_if and not raw_when:
        cond_part = m_if.group(1).strip()
        then_part = m_if.group(2).strip()
        else_part = (m_if.group(3) or "").strip()

        then_assign = _split_inline_assignment(then_part, resolved_scope)
        if then_assign is not None:
            a_scope, a_target, then_part = then_assign
            if not resolved_target:
                resolved_target = a_target
                if resolved_scope is None:
                    resolved_scope = a_scope

        if else_part:
            else_assign = _split_inline_assignment(else_part, resolved_scope)
            if else_assign is not None:
                _, _, else_part = else_assign
            raw_expr = f"({then_part}) if ({cond_part}) else ({else_part})"
        else:
            raw_when = cond_part
            raw_expr = then_part
    else:
        assign = _split_inline_assignment(raw_expr, resolved_scope)
        if assign is not None:
            a_scope, a_target, expanded_rhs = assign
            if not resolved_target:
                resolved_target = a_target
                if resolved_scope is None:
                    resolved_scope = a_scope
            raw_expr = expanded_rhs

    final_scope, target = _parse_rule_target(resolved_target, resolved_scope)
    if final_scope is None and target in RESERVED_SCHEMA_NAMES:
        raise ValueError(f"Cannot target reserved entity field '{target}'.")

    expr_for_ast = _rewrite_safe_dotted_refs(raw_expr)
    when_for_ast = _rewrite_safe_dotted_refs(raw_when) if raw_when else ""

    compiled_expr = compile_safe_rule_expr(expr_for_ast)
    compiled_when = compile_safe_rule_expr(when_for_ast) if when_for_ast else None
    scoped_kinds = _normalize_applies_to(applies_to)
    scoped_keys = {normalize_kind_key(k) for k in scoped_kinds}

    in_scopes: list[str] = []
    if in_scope is not None:
        raw_is = in_scope if isinstance(in_scope, list) else [in_scope]
        for s_item in raw_is[:12]:
            if str(s_item or "").strip():
                try:
                    in_scopes.append(sanitize_scope_id(s_item))
                except ValueError:
                    continue

    target_disp = f"{final_scope}.{target}" if final_scope else target
    scope_prefix = f"[{', '.join(scoped_kinds)}] " if scoped_kinds else ""
    in_scope_prefix = f"@{','.join(in_scopes)} " if in_scopes else ""
    when_prefix = f"if {raw_when}: " if raw_when else ""
    auto_label = f"{in_scope_prefix}{scope_prefix}{when_prefix}{target_disp} = {raw_expr}"

    return {
        "id": str(rule_id or "") or "",
        "target": target,
        "target_scope": final_scope,
        "in_scope": in_scopes,
        "expr": raw_expr,
        "when": raw_when,
        "applies_to": scoped_kinds,
        "label": (label or auto_label)[:110],
        "compiled": compiled_expr,
        "compiled_when": compiled_when,
        "scoped_keys": scoped_keys,
        "in_scope_set": set(in_scopes),
    }


def strip_compiled_rule(rule: dict[str, Any]) -> dict[str, Any]:
    """Return JSON-serializable metadata dict for a compiled rule."""
    out: dict[str, Any] = {
        "id": str(rule.get("id") or ""),
        "target": str(rule.get("target") or ""),
        "expr": str(rule.get("expr") or ""),
        "label": str(rule.get("label") or ""),
    }
    if rule.get("when"):
        out["when"] = str(rule["when"])
    if rule.get("applies_to"):
        out["applies_to"] = list(rule["applies_to"])
    if rule.get("target_scope"):
        out["scope"] = str(rule["target_scope"])
    if rule.get("in_scope"):
        out["in_scope"] = list(rule["in_scope"])
    return out


def _normalize_attr_schema(raw: dict[str, Any]) -> dict[str, Any] | None:
    try:
        name = sanitize_attr_name(raw.get("name") or raw.get("key"))
    except ValueError:
        return None
    if name in RESERVED_SCHEMA_NAMES:
        return None

    raw_type = str(raw.get("type") or "number").strip().lower()
    if raw_type in ("int", "float", "numeric", "scalar"):
        attr_type = "number"
    elif raw_type in ("str", "string"):
        attr_type = "text"
    elif raw_type in ("bool",):
        attr_type = "boolean"
    elif raw_type in ("number", "text", "boolean", "enum"):
        attr_type = raw_type
    else:
        attr_type = "number"

    attr: dict[str, Any] = {"name": name, "type": attr_type}
    if attr_type == "number":
        for bound_key in ("min", "max"):
            bval = raw.get(bound_key)
            if isinstance(bval, (int, float)) and math.isfinite(float(bval)):
                attr[bound_key] = round(float(bval), 4)
        if "min" in attr and "max" in attr and attr["min"] > attr["max"]:
            attr["min"], attr["max"] = attr["max"], attr["min"]

    if isinstance(raw.get("options"), list):
        opts = [str(o).strip()[:48] for o in raw["options"][:24] if str(o).strip()]
        if opts:
            attr["options"] = opts

    if "default" in raw and raw["default"] is not None:
        dval = raw["default"]
        if attr_type == "number" and isinstance(dval, (int, float)):
            fval = float(dval)
            if math.isfinite(fval):
                if "min" in attr:
                    fval = max(attr["min"], fval)
                if "max" in attr:
                    fval = min(attr["max"], fval)
                attr["default"] = round(fval, 4)
        elif attr_type == "boolean":
            attr["default"] = bool(dval)
        else:
            attr["default"] = str(dval)[:MAX_RULE_STR_LEN]

    if isinstance(raw.get("unit"), str) and raw["unit"].strip():
        attr["unit"] = raw["unit"].strip()[:16]
    if isinstance(raw.get("description"), str) and raw["description"].strip():
        attr["description"] = raw["description"].strip()[:120]
    return attr


def normalize_entity_schemas(raw: Any) -> dict[str, dict[str, Any]]:
    """Normalize dict or list of dynamic per-simulation entity type schemas."""
    if not raw:
        return {}
    entries: list[tuple[str | None, dict[str, Any]]] = []
    if isinstance(raw, dict):
        for k, v in list(raw.items())[:32]:
            if isinstance(v, dict):
                entries.append((str(k), v))
    elif isinstance(raw, list):
        for v in raw[:32]:
            if isinstance(v, dict):
                entries.append((None, v))

    normalized: dict[str, dict[str, Any]] = {}
    for key_hint, spec in entries:
        kind_display = sanitize_kind_name(spec.get("kind") or key_hint or "entity")
        key = normalize_kind_key(kind_display)
        attrs: list[dict[str, Any]] = []
        seen_attrs: set[str] = set()
        raw_attrs = spec.get("attributes")
        if isinstance(raw_attrs, list):
            for raw_a in raw_attrs[:32]:
                if isinstance(raw_a, dict):
                    norm_a = _normalize_attr_schema(raw_a)
                    if norm_a and norm_a["name"] not in seen_attrs:
                        seen_attrs.add(norm_a["name"])
                        attrs.append(norm_a)
        elif isinstance(raw_attrs, dict):
            for ak, av in list(raw_attrs.items())[:32]:
                if isinstance(av, dict):
                    norm_a = _normalize_attr_schema({"name": ak, **av})
                    if norm_a and norm_a["name"] not in seen_attrs:
                        seen_attrs.add(norm_a["name"])
                        attrs.append(norm_a)

        schema_entry: dict[str, Any] = {
            "kind": kind_display,
            "attributes": attrs,
        }
        if isinstance(spec.get("description"), str) and spec["description"].strip():
            schema_entry["description"] = spec["description"].strip()[:180]
        if isinstance(spec.get("color"), str) and spec["color"].strip():
            schema_entry["color"] = spec["color"].strip()[:32]
        if isinstance(spec.get("parent_kinds"), list):
            p_kinds = [
                sanitize_kind_name(p)
                for p in spec["parent_kinds"][:12]
                if str(p or "").strip()
            ]
            if p_kinds:
                schema_entry["parent_kinds"] = p_kinds
        normalized[key] = schema_entry
    return normalized


def resolve_entity_schema(
    entity_schemas: dict[str, dict[str, Any]] | None,
    kind: str,
) -> dict[str, Any] | None:
    """Case-insensitive lookup of an entity type schema by kind."""
    if not entity_schemas:
        return None
    key = normalize_kind_key(kind)
    return entity_schemas.get(key)


def coerce_and_clamp_value(attr_schema: dict[str, Any] | None, val: Any) -> Any:
    """Coerce and clamp an attribute value to schema type and optional min/max bounds."""
    if attr_schema is None:
        if isinstance(val, float):
            return round(val, 4) if math.isfinite(val) else 0.0
        if isinstance(val, str):
            return val[:MAX_RULE_STR_LEN]
        return val

    atype = str(attr_schema.get("type") or "number")
    if atype == "number":
        try:
            fval = float(val)
        except (TypeError, ValueError):
            fval = float(attr_schema.get("default") or 0.0)
        if not math.isfinite(fval):
            fval = float(attr_schema.get("default") or 0.0)
        if isinstance(attr_schema.get("min"), (int, float)):
            fval = max(float(attr_schema["min"]), fval)
        if isinstance(attr_schema.get("max"), (int, float)):
            fval = min(float(attr_schema["max"]), fval)
        return round(fval, 4)
    if atype == "boolean":
        if isinstance(val, str):
            return val.strip().lower() in ("1", "true", "yes", "on")
        return bool(val)
    text = str(val if val is not None else (attr_schema.get("default") or ""))[:MAX_RULE_STR_LEN]
    opts = attr_schema.get("options")
    if atype == "enum" and isinstance(opts, list) and opts and text not in opts:
        lower_map = {str(o).lower(): str(o) for o in opts}
        text = lower_map.get(text.lower(), text)
    return text


def _coerce_scalar_value(val: Any) -> Any:
    """Sanitize a dynamic scalar value preserving bool, int, finite float, or bounded str."""
    if isinstance(val, bool):
        return val
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        return round(val, 4) if math.isfinite(val) else None
    if isinstance(val, str):
        return val[:MAX_RULE_STR_LEN]
    return None


def _default_for_attr_schema(attr: dict[str, Any]) -> Any:
    if "default" in attr:
        return coerce_and_clamp_value(attr, attr["default"])
    atype = str(attr.get("type") or "number")
    if atype == "boolean":
        return False
    if atype in ("text", "enum"):
        opts = attr.get("options") or []
        return str(opts[0]) if opts else ""
    lo = attr.get("min")
    return round(float(lo), 4) if isinstance(lo, (int, float)) else 0.0


def _apply_attr_schemas_to_dict(
    target: dict[str, Any],
    attrs: list[dict[str, Any]],
) -> None:
    for attr in attrs:
        aname = str(attr.get("name") or "")
        if not aname:
            continue
        if aname in target:
            target[aname] = coerce_and_clamp_value(attr, target[aname])
        else:
            target[aname] = _default_for_attr_schema(attr)


def apply_schema_to_entity(
    entity: dict[str, Any],
    entity_schemas: dict[str, dict[str, Any]] | None,
) -> dict[str, Any]:
    """Populate missing schema attribute defaults and enforce min/max bounds on `entity`."""
    schema = resolve_entity_schema(entity_schemas, str(entity.get("kind") or ""))
    st = entity.setdefault("state", {})
    if schema is None:
        return entity

    if not entity.get("color") and schema.get("color"):
        entity["color"] = str(schema["color"])

    state_attrs: list[dict[str, Any]] = []
    for attr in schema.get("attributes") or []:
        aname = str(attr.get("name") or "")
        if not aname:
            continue
        if aname in TOP_LEVEL_NUMERIC_ATTRS:
            raw_v = entity.get(aname, st.get(aname, attr.get("default")))
            if raw_v is not None:
                clamped = coerce_and_clamp_value(attr, raw_v)
                if aname == "mass" and isinstance(clamped, (int, float)):
                    clamped = max(0.05, float(clamped))
                entity[aname] = clamped
            continue
        state_attrs.append(attr)
    _apply_attr_schemas_to_dict(st, state_attrs)
    return entity


def sanitize_entity_state(raw_state: Any, *, max_keys: int = 32) -> dict[str, Any]:
    """Sanitize dynamic entity state dictionary preserving numbers, booleans, and text."""
    if not isinstance(raw_state, dict):
        return {}
    clean: dict[str, Any] = {}
    for k, v in list(raw_state.items())[:max_keys]:
        key_clean = str(k or "").strip()[:48]
        if not key_clean or key_clean.startswith("_"):
            continue
        sv = _coerce_scalar_value(v)
        if sv is not None:
            clean[key_clean] = sv
    return clean


def sanitize_scope_id(raw: Any) -> str:
    """Validate and normalize a spatial scope identifier."""
    text = re.sub(r"[\s-]+", "_", str(raw or "").strip().lower())[:40]
    if not text or not _SAFE_SCOPE_ID_RE.match(text):
        raise ValueError(f"Invalid scope id: {raw!r}")
    return text


def normalize_env_schema(raw: Any) -> dict[str, dict[str, Any]]:
    """Normalize environment_schema dict or attribute list keyed by attribute name."""
    env_schema: dict[str, dict[str, Any]] = {}
    if isinstance(raw, dict):
        for ak, av in list(raw.items())[:32]:
            if isinstance(av, dict):
                norm_a = _normalize_attr_schema({"name": ak, **av})
                if norm_a:
                    env_schema[norm_a["name"]] = norm_a
    elif isinstance(raw, list):
        for av in raw[:32]:
            if isinstance(av, dict):
                norm_a = _normalize_attr_schema(av)
                if norm_a:
                    env_schema[norm_a["name"]] = norm_a
    return env_schema


def sanitize_env_state(raw: Any, *, exclude_reserved: bool = False) -> dict[str, Any]:
    """Sanitize arbitrary domain-specific environment state properties."""
    if not isinstance(raw, dict):
        return {}
    env_state: dict[str, Any] = {}
    for k, v in list(raw.items())[:48]:
        key_clean = str(k or "").strip()[:48]
        if not key_clean or key_clean.startswith("_"):
            continue
        if exclude_reserved and key_clean in SCOPE_RESERVED_ENV_KEYS:
            continue
        sv = _coerce_scalar_value(v)
        if sv is not None:
            env_state[key_clean] = sv
    return env_state


def normalize_observation_lens(raw: Any) -> dict[str, Any]:
    """Normalize optional observation-lens metadata (active slice/frame over the world)."""
    if not isinstance(raw, dict):
        return {}
    out: dict[str, Any] = {}
    if isinstance(raw.get("name"), str) and raw["name"].strip():
        out["name"] = raw["name"].strip()[:80]
    if isinstance(raw.get("focus"), str) and raw["focus"].strip():
        out["focus"] = raw["focus"].strip()[:160]
    if isinstance(raw.get("domains"), list):
        doms = [str(d).strip()[:40] for d in raw["domains"][:16] if str(d or "").strip()]
        if doms:
            out["domains"] = list(dict.fromkeys(doms))
    if isinstance(raw.get("visible_kinds"), list):
        vk = [sanitize_kind_name(k) for k in raw["visible_kinds"][:24] if str(k or "").strip()]
        if vk:
            out["visible_kinds"] = list(dict.fromkeys(vk))
    return copy.deepcopy(out)


# ---------------------------------------------------------------------------
# Spatial scopes — dynamic per-simulation layered environment definitions
# ---------------------------------------------------------------------------

_SAFE_SCOPE_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,39}$")

SCOPE_RESERVED_ENV_KEYS = frozenset({
    "scope_id", "label", "parent_scope", "active_systems",
    "entity_kinds", "view", "environment_schema",
})


def _normalize_scope_view(raw: Any) -> dict[str, Any]:
    """Normalize optional visual configuration for a spatial scope."""
    if not isinstance(raw, dict):
        return {}
    out: dict[str, Any] = {}
    if isinstance(raw.get("mode"), str) and raw["mode"].strip():
        val = raw["mode"].strip().lower()
        if val in ("2d", "3d", "hybrid"):
            out["mode"] = val
    for key in ("ground_style", "terrain_shape", "biome", "scale"):
        if isinstance(raw.get(key), str) and raw[key].strip():
            out[key] = raw[key].strip().lower()[:32]
    for key in ("background", "ambient_color", "accent_color", "ground_color"):
        if isinstance(raw.get(key), str) and raw[key].strip():
            out[key] = raw[key].strip()[:32]
    if isinstance(raw.get("floor_radius"), (int, float)):
        out["floor_radius"] = max(1.0, min(50.0, float(raw["floor_radius"])))
    if "water_surround" in raw and isinstance(raw["water_surround"], bool):
        out["water_surround"] = raw["water_surround"]
    if isinstance(raw.get("terrain_roughness"), (int, float)):
        out["terrain_roughness"] = max(0.0, min(1.0, float(raw["terrain_roughness"])))
    return out


def normalize_spatial_scope(raw: dict[str, Any], *, key_hint: str = "") -> dict[str, Any]:
    """Normalize a single spatial scope definition."""
    scope_id = sanitize_scope_id(raw.get("scope_id") or raw.get("id") or key_hint)
    label = str(raw.get("label") or raw.get("name") or scope_id).strip()[:80]
    parent_scope = None
    if isinstance(raw.get("parent_scope"), str) and raw["parent_scope"].strip():
        try:
            parent_scope = sanitize_scope_id(raw["parent_scope"])
        except ValueError:
            parent_scope = None

    env_state = sanitize_env_state(raw.get("environment"), exclude_reserved=True)
    env_schema = normalize_env_schema(raw.get("environment_schema"))

    scope_systems: list[str] = []
    if isinstance(raw.get("active_systems"), list):
        scope_systems = [str(s).strip()[:32] for s in raw["active_systems"][:16] if str(s).strip()]

    entity_kinds: list[str] = []
    if isinstance(raw.get("entity_kinds"), list):
        entity_kinds = [sanitize_kind_name(k) for k in raw["entity_kinds"][:32] if str(k or "").strip()]

    scope_entry: dict[str, Any] = {
        "scope_id": scope_id,
        "label": label,
        "environment": env_state,
    }
    if parent_scope:
        scope_entry["parent_scope"] = parent_scope
    if env_schema:
        scope_entry["environment_schema"] = env_schema
    if scope_systems:
        scope_entry["active_systems"] = scope_systems
    if entity_kinds:
        scope_entry["entity_kinds"] = entity_kinds
    for meta_key in ("scale_unit", "time_unit", "description"):
        if isinstance(raw.get(meta_key), str) and raw[meta_key].strip():
            scope_entry[meta_key] = raw[meta_key].strip()[:120 if meta_key == "description" else 48]

    view = _normalize_scope_view(raw.get("view"))
    if view:
        scope_entry["view"] = view

    apply_scope_env_schema(scope_entry)
    return scope_entry


def normalize_spatial_scopes(raw: Any) -> dict[str, dict[str, Any]]:
    """Normalize dict or list of spatial scope definitions, keyed by scope_id."""
    if not raw:
        return {}
    entries: list[tuple[str | None, dict[str, Any]]] = []
    if isinstance(raw, dict):
        for k, v in list(raw.items())[:24]:
            if isinstance(v, dict):
                entries.append((str(k), v))
    elif isinstance(raw, list):
        for v in raw[:24]:
            if isinstance(v, dict):
                entries.append((None, v))

    scopes: dict[str, dict[str, Any]] = {}
    for key_hint, spec in entries:
        try:
            scope = normalize_spatial_scope(spec, key_hint=key_hint or "")
        except ValueError:
            continue
        scopes[scope["scope_id"]] = scope
    return scopes


def apply_env_schema_dict(
    env_state: dict[str, Any],
    env_schema: dict[str, dict[str, Any]] | None,
) -> dict[str, Any]:
    """Apply environment_schema defaults and clamping to an environment state dict."""
    if not isinstance(env_schema, dict) or not env_schema:
        return env_state
    _apply_attr_schemas_to_dict(env_state, list(env_schema.values()))
    return env_state


def apply_scope_env_schema(scope: dict[str, Any]) -> dict[str, Any]:
    """Apply environment_schema defaults and clamping to scope environment state."""
    env = scope.setdefault("environment", {})
    schema = scope.get("environment_schema")
    if isinstance(env, dict) and isinstance(schema, dict):
        apply_env_schema_dict(env, schema)
    return scope


def resolve_entity_scope_id(
    entity: dict[str, Any],
    spatial_scopes: dict[str, dict[str, Any]] | None,
    active_scope: str | None = None,
) -> str | None:
    """Resolve which spatial scope an entity belongs to (explicit scope_id, kind mapping, or fallback)."""
    if not spatial_scopes:
        return None
    explicit = entity.get("scope_id")
    if isinstance(explicit, str) and explicit.strip():
        try:
            sid = sanitize_scope_id(explicit)
            if sid in spatial_scopes:
                return sid
        except ValueError:
            pass
    kind_key = normalize_kind_key(str(entity.get("kind") or ""))
    if kind_key:
        for sid, sc in spatial_scopes.items():
            for ek in sc.get("entity_kinds") or []:
                if normalize_kind_key(ek) == kind_key:
                    return sid
    if active_scope and active_scope in spatial_scopes:
        return active_scope
    return next(iter(spatial_scopes))


def build_scope_rule_vars(
    scopes: dict[str, dict[str, Any]] | None,
    *,
    active_scope: str | None = None,
    active_env_state: dict[str, Any] | None = None,
    scope_aggregates: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build flattened rule-accessible variables for all scope environments, aggregates, and ``env.<attr>``."""
    out: dict[str, Any] = {}
    if scopes:
        for sid, sc in scopes.items():
            env = sc.get("environment")
            if isinstance(env, dict):
                for k, v in env.items():
                    if isinstance(v, (int, float, bool, str)):
                        out[f"scope__{sid}__{k}"] = v
                        out[f"scope_{sid}_{k}"] = v
            if scope_aggregates and sid in scope_aggregates:
                for ak, av in scope_aggregates[sid].items():
                    if isinstance(av, (int, float, bool, str)):
                        out.setdefault(f"scope__{sid}__{ak}", av)
                        out.setdefault(f"scope_{sid}_{ak}", av)
        if active_scope and active_scope in scopes:
            act_env = scopes[active_scope].get("environment") or {}
            for k, v in act_env.items():
                if isinstance(v, (int, float, bool, str)):
                    out[f"env__{k}"] = v
    if active_env_state:
        for k, v in active_env_state.items():
            if isinstance(v, (int, float, bool, str)):
                out.setdefault(f"env__{k}", v)
    return out


def compute_aggregate_rule_vars(entities: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Compute entity aggregate variables (entity_count, population, mean_*, sum_*, min_*, max_*)."""
    n = len(entities)
    out: dict[str, Any] = {"entity_count": n, "population": n}
    if n == 0:
        out["mean_mass"] = 0.0
        out["total_mass"] = 0.0
        out["mean_speed"] = 0.0
        return out

    masses = [max(0.05, float(e.get("mass", 1.0))) for e in entities.values()]
    speeds = [
        math.sqrt(
            float(e.get("vx", 0.0)) ** 2
            + float(e.get("vy", 0.0)) ** 2
            + float(e.get("vz", 0.0)) ** 2
        )
        for e in entities.values()
    ]
    out["mean_mass"] = round(sum(masses) / n, 4)
    out["total_mass"] = round(sum(masses), 4)
    out["mean_speed"] = round(sum(speeds) / n, 4)

    buckets: dict[str, list[float]] = {}
    for ent in entities.values():
        st = ent.get("state")
        if not isinstance(st, dict):
            continue
        for k, v in st.items():
            if isinstance(v, bool):
                buckets.setdefault(k, []).append(1.0 if v else 0.0)
            elif isinstance(v, (int, float)) and math.isfinite(float(v)):
                buckets.setdefault(k, []).append(float(v))
                if len(buckets) >= 32:
                    continue

    for k, vals in buckets.items():
        s = sum(vals)
        out[f"mean_{k}"] = round(s / len(vals), 4)
        out[f"sum_{k}"] = round(s, 4)
        out[f"min_{k}"] = round(min(vals), 4)
        out[f"max_{k}"] = round(max(vals), 4)
    return out
