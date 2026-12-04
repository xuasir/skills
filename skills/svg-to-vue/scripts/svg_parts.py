"""Inspect an SVG design or extract a single embedded bitmap, using Python 3."""

import argparse
import base64
import json
import re
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

SVG = "{http://www.w3.org/2000/svg}"
XLINK = "{http://www.w3.org/1999/xlink}href"
URL_FRAGMENT = re.compile(r"""url\(\s*['"]?#([^\s)'"]+)['"]?\s*\)""")
BITMAP_SUFFIXES = {
    "image/png": {".png"}, "image/jpeg": {".jpg", ".jpeg"},
    "image/gif": {".gif"}, "image/webp": {".webp"}, "image/avif": {".avif"},
}
LAYER_ATTRS = (
    "id", "class", "x", "y", "width", "height", "viewBox", "rx", "ry",
    "transform", "fill", "stroke", "opacity", "filter", "mask", "clip-path",
)


def name(node):
    return node.tag.rsplit("}", 1)[-1]


def href(node):
    return node.get("href", node.get(XLINK, ""))


def image_source(value):
    if value.startswith("data:"):
        header = value[5:].partition(",")[0]
        return {"kind": "embedded", "mediaType": header.split(";")[0]}
    if value.startswith("#"):
        return {"kind": "fragment", "target": value}
    return {"kind": "external", "target": value} if value else {"kind": "empty"}


def bitmap_nodes(root):
    return list(root.iter(SVG + "image"))


def inspect(root):
    tags = Counter()
    ids = set()
    used = set()
    samples = []
    for node in root.iter():
        tags[name(node)] += 1
        if node.get("id"):
            ids.add(node.get("id"))
        if href(node).startswith("#"):
            used.add(href(node)[1:])
        for value in node.attrib.values():
            if "url(" in value and not value.startswith("data:"):
                used.update(URL_FRAGMENT.findall(value))
        if node.tag == SVG + "style":
            used.update(URL_FRAGMENT.findall(node.text or ""))
        if node.tag == SVG + "text" and len(samples) < 6:
            samples.append("".join(node.itertext()).strip()[:100])
    return {
        "canvas": {k: root.get(k) for k in ("width", "height", "viewBox", "preserveAspectRatio")},
        "tags": dict(tags.most_common()), "textSamples": samples,
        "images": [
            {"index": number, "drawWidth": node.get("width"), "drawHeight": node.get("height"),
             **image_source(href(node))}
            for number, node in enumerate(bitmap_nodes(root), 1)
        ],
        "unresolvedFragmentIds": sorted(used - ids),
    }


def layers(root, selector, start):
    if start < 0:
        raise ValueError("--start must be zero or greater")
    base, *indices = selector.split("/")
    if base == "root":
        node = root
    elif base.startswith("#"):
        node = next((el for el in root.iter() if el.get("id") == base[1:]), None)
        if node is None:
            raise ValueError(f"unknown layer ID: {base}")
    else:
        raise ValueError("start a selector with root or #id")
    for index in indices:
        if not index.isdecimal() or int(index) >= len(node):
            raise ValueError(f"invalid child index in {selector}")
        node = node[int(index)]
    rows = []
    for i, child in enumerate(node[start:start + 40], start):
        row = {key: child.get(key) for key in LAYER_ATTRS if child.get(key) is not None}
        if href(child):
            row["source"] = image_source(href(child))
        rows.append({"selector": f"{selector}/{i}", "tag": name(child), "children": len(child), **row})
    return {"selector": selector, "tag": name(node), "children": len(node), "layers": rows}


def extract_image(root, index, output):
    images = bitmap_nodes(root)
    if not 1 <= index <= len(images):
        raise ValueError(f"no image with index {index}; inspect lists available images")
    header, sep, payload = href(images[index - 1]).partition(",")
    if not sep or not header.startswith("data:"):
        raise ValueError("selected image is not embedded")
    media, *params = header[5:].lower().split(";")
    if media not in BITMAP_SUFFIXES or "base64" not in params:
        raise ValueError(f"expected a base64 PNG, JPEG, GIF, WebP or AVIF; found {header[:80]}")
    if output.suffix.lower() not in BITMAP_SUFFIXES[media]:
        raise ValueError(f"expected file extension for {media}: {', '.join(sorted(BITMAP_SUFFIXES[media]))}")
    data = base64.b64decode("".join(payload.split()), validate=True)
    with output.open("xb") as stream:
        stream.write(data)
    return {"file": str(output), "mediaType": media, "bytes": len(data)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for cmd in ("inspect", "layers", "image"):
        sub = commands.add_parser(cmd)
        sub.add_argument("svg", type=Path)
        if cmd == "layers":
            sub.add_argument("selector", nargs="?", default="root")
            sub.add_argument("--start", type=int, default=0, help="first of up to 40 children")
        elif cmd == "image":
            sub.add_argument("index", type=int, help="1-based image index from inspect")
            sub.add_argument("output", type=Path, help="new file, with matching image extension")
    args = parser.parse_args()
    try:
        root = ET.parse(args.svg).getroot()
        if root.tag != SVG + "svg":
            raise ValueError("expected an SVG document in the SVG namespace")
        if args.command == "inspect":
            result = inspect(root)
        elif args.command == "layers":
            result = layers(root, args.selector, args.start)
        else:
            result = extract_image(root, args.index, args.output)
    except (OSError, ValueError, ET.ParseError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
