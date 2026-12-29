"""Small JSON Schema constructors shared by the MCP result declarations."""

TEXT = {"type": "string"}
INTEGER = {"type": "integer"}
NUMBER = {"type": "number"}
BOOLEAN = {"type": "boolean"}


def obj(fields, *, optional=()):
    """Known output fields, allowing newer clients to add more fields."""
    return {
        "type": "object",
        "properties": fields,
        "required": [key for key in fields if key not in optional],
    }


def array(items):
    return {"type": "array", "items": items}


def nullable(schema):
    """Null is a reported value, independent of whether the field may be absent."""
    if set(schema) == {"type"} and isinstance(schema["type"], str):
        return {"type": [schema["type"], "null"]}
    return {"anyOf": [schema, {"type": "null"}]}
