"""Text-box styling shared by graph and spectrum annotations."""
import json
import math
import re

from ..app import mcp
from ..labtalk_safe import labtalk_name, labtalk_text, validate_text_escapes
from ..origin_connection import activate_window, execute_labtalk, get_lt_str, get_lt_var, require_graph
from ..originpro_backend import get_api, is_available

_HAN = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]+")
_FONT = re.compile(r"\\f:([^(]+)\(")


_TOKEN = re.compile(r"\\(?:f:[^()\\]+\(|[biu+\-g]\(|\(\d+\))|[()\\]")
_PARENS = str.maketrans({"(": r"\(40)", ")": r"\(41)"})


def _font_runs(text, start=0, *, nested=False, style=True):
    """Format literal spans and keep existing font and Greek scopes intact."""
    pieces = []
    needs_default = False
    literal_depth = 0
    pos = start
    while pos < len(text):
        match = _TOKEN.search(text, pos)
        end = match.start() if match else len(text)
        plain = text[pos:end]
        if plain:
            pieces.append(_HAN.sub(lambda m: rf"\f:SimSun({m[0]})", plain) if style else plain)
            needs_default = True
        if not match:
            break
        token = match[0]
        pos = match.end()
        if token == ")" and nested and not literal_depth:
            return "".join(pieces), pos, needs_default
        if token in {"(", ")"}:
            if nested:
                literal_depth += 1 if token == "(" else -1
            pieces.append(token.translate(_PARENS) if style else token)
            needs_default = True
        elif token == "\\":
            raise ValueError(f"Malformed Origin annotation markup at character {match.start() + 1}.")
        elif token.startswith(r"\("):
            pieces.append(token)
            needs_default = True
        else:
            own_font = token.startswith(r"\f:")
            preserve = not style or own_font or token == r"\g("
            inner, pos, _ = _font_runs(text, pos, nested=True, style=not preserve)
            pieces.append(token + inner + ")")
            needs_default |= not own_font
    if nested:
        raise ValueError("Unclosed Origin annotation markup.")
    return "".join(pieces), len(text), needs_default


def annotation_text(text):
    """Assign fonts to unstyled spans while preserving explicit font scopes."""
    if not isinstance(text, str) or not text.strip() or not text.isprintable():
        raise ValueError("Supply nonempty printable annotation text.")
    validate_text_escapes(text, "annotation")
    try:
        rendered, _, needs_default = _font_runs(text)
    except RecursionError as exc:
        raise ValueError("Origin annotation markup is nested too deeply.") from exc
    return rf"\f:Times New Roman({rendered})" if needs_default else rendered


def _target(graph_name, name, layer):
    graph_name = labtalk_name(graph_name, "graph_name")
    name = labtalk_name(name, "annotation name")
    if type(layer) is not int or layer < 1:
        raise ValueError("layer must be a positive integer.")
    require_graph(graph_name)
    activate_window(graph_name, "graph_name")
    if is_available():
        graph = get_api().find_graph(graph_name)
        if graph is None or layer > len(graph):
            raise ValueError(f"Graph {graph_name!r} has no layer {layer}.")
        graph_layer = graph[layer - 1]
        graph_layer.activate()
        return graph_layer, name
    if not execute_labtalk(f"page.active={layer};") or int(get_lt_var("page.active")) != layer:
        raise ValueError(f"Graph {graph_name!r} has no layer {layer}.")
    return None, name


def _read(graph_layer, name):
    if graph_layer is not None:
        label = graph_layer.label(name)
        if label is None or int(label.obj.GetObjectType()) != 2:
            raise ValueError(f"No text box named {name!r} in the selected layer.")
        return label.text, int(label.get_int("fsize"))
    value = get_lt_str(f"{name}.text$") or ""
    if not value or value == f"{name}.text$":
        raise ValueError(f"No readable text box named {name!r} in the selected layer.")
    return value, int(get_lt_var(f"{name}.fsize"))


def _equivalent(value):
    aliases = {"默认: 宋体": "SimSun", "宋体": "SimSun",
               "默认: Times New Roman": "Times New Roman"}
    value = _FONT.sub(lambda m: rf"\f:{aliases.get(m[1], m[1])}(", value)
    return value.replace(r"\(40)", "(").replace(r"\(41)", ")")


def _write(graph_layer, name, formatted, font_size=0):
    if type(font_size) is not int or not 0 <= font_size <= 144:
        raise ValueError("font_size must be 0 (keep current) or an integer up to 144 pt.")
    if graph_layer is not None:
        label = graph_layer.label(name)
        if label is None or int(label.obj.GetObjectType()) != 2:
            raise ValueError(f"No text box named {name!r} in the selected layer.")
        label.text = formatted
        if font_size:
            label.set_int("fsize", font_size)
    else:
        literal = labtalk_text(formatted, "annotation")
        size = f"{name}.fsize={font_size};" if font_size else ""
        if not execute_labtalk(f"{name}.text$={literal};{size}"):
            raise RuntimeError(f"Origin did not set text box {name!r}.")
    readback, size = _read(graph_layer, name)
    if _equivalent(readback) != _equivalent(formatted) or font_size and size != font_size:
        raise RuntimeError(f"Origin did not retain the text or font runs for {name!r}: expected {formatted!r}, got {readback!r}; size {size}.")
    return {"name": name, "text": readback, "fonts": list(dict.fromkeys(_FONT.findall(_equivalent(readback)))),
            "font_size": size}


def put_annotation(graph_name, name, text, x, y, *, layer=1, percent=False, font_size=0):
    formatted = annotation_text(text)
    if any(isinstance(v, bool) or not isinstance(v,(int,float)) or not math.isfinite(v) for v in (x,y)):
        raise ValueError("Annotation coordinates must be finite numbers.")
    graph_layer, name = _target(graph_name, name, layer)
    # Use LabTalk only for placement. A constant placeholder cannot expand into
    # commands; the real text is assigned through the selected native object.
    mode = "-p" if percent else "-a"
    if not execute_labtalk(f"label {mode} {float(x)} {float(y)} -n {name} placeholder;"):
        raise RuntimeError(f"Origin could not place text box {name!r}.")
    return _write(graph_layer, name, formatted, font_size)


@mcp.tool()
def inspect_text_annotation(graph_name: str, name: str, layer: int = 1) -> str:
    """Read a named text box, its stored Origin font runs and its font size."""
    graph_layer, name = _target(graph_name, name, layer)
    text, size = _read(graph_layer, name)
    return json.dumps({"name": name,"layer": layer,"text": text,"font_size": size,
                       "fonts": list(dict.fromkeys(_FONT.findall(_equivalent(text))))}, ensure_ascii=False)


@mcp.tool()
def style_text_annotation(graph_name: str, name: str, layer: int = 1, font_size: int = 0) -> str:
    """Apply Times New Roman and SimSun to an existing named text box.

    Preserves text, placement and explicit rich-text font overrides. Use
    font_size=0 to retain the existing point size. Layer numbering starts at 1.
    """
    graph_layer, name = _target(graph_name, name, layer)
    text, _ = _read(graph_layer, name)
    return json.dumps(_write(graph_layer, name, annotation_text(text), font_size), ensure_ascii=False)
