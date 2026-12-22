"""
Validation of tool arguments against the subset of JSON Schema that the tools
declare, so that the published schema and the check cannot drift apart.
"""


class ArgumentError(ValueError):
    pass


def _is_type(value, name):
    if name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if name == "boolean":
        return isinstance(value, bool)
    if name == "array":
        return isinstance(value, list)
    if name == "object":
        return isinstance(value, dict)
    return isinstance(value, str)


def _check_value(name, value, spec):
    if not _is_type(value, spec["type"]):
        raise ArgumentError(f"'{name}' must be of type {spec['type']}.")
    if "enum" in spec and value not in spec["enum"]:
        raise ArgumentError(f"'{name}' must be one of: {', '.join(spec['enum'])}.")
    if "minimum" in spec and value < spec["minimum"]:
        raise ArgumentError(f"'{name}' must be at least {spec['minimum']}.")
    if "maximum" in spec and value > spec["maximum"]:
        raise ArgumentError(f"'{name}' must be at most {spec['maximum']}.")
    if "minLength" in spec and len(value.strip()) < spec["minLength"]:
        raise ArgumentError(f"'{name}' must not be empty.")
    if "maxLength" in spec and len(value) > spec["maxLength"]:
        raise ArgumentError(
            f"'{name}' must not be longer than {spec['maxLength']} characters."
        )


def _clean_value(name, value, spec):
    _check_value(name, value, spec)
    if spec["type"] == "object":
        return clean_arguments(value, spec)
    if spec["type"] == "array":
        if len(value) > spec["maxItems"]:
            raise ArgumentError(f"'{name}' may have {spec['maxItems']} items at most.")
        return [_clean_value(name, item, spec["items"]) for item in value]
    return value


def clean_arguments(arguments, schema):
    """Return the arguments completed with defaults, or raise ArgumentError."""
    properties = schema["properties"]
    unknown = sorted(set(arguments) - set(properties))
    if unknown:
        raise ArgumentError(f"Unknown argument: {', '.join(unknown)}.")
    cleaned = {}
    for name, spec in properties.items():
        if arguments.get(name) is None:
            if name in schema.get("required", ()):
                raise ArgumentError(f"'{name}' is required.")
            cleaned[name] = spec.get("default")
            continue
        cleaned[name] = _clean_value(name, arguments[name], spec)
    return cleaned
