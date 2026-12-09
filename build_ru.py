"""Builds bot_data_ru.json from the Mini App's Russian texts (gistalogiya/js/data_ru.js).

Run from this folder:  python build_ru.py ../gistalogiya/js/data_ru.js
The HTML is reduced to the tags Telegram accepts (b, i, u, s, code, pre).
"""
import html
import json
import os
import re
import sys

ALLOWED = ("b", "strong", "i", "em", "u", "s", "code", "pre")
SAFE_ENTITIES = ("lt", "gt", "amp", "quot")


def clean_html(text):
    if not text:
        return ""
    t = re.sub(r"<br\s*/?>", "\n", text)
    t = re.sub(r"</?(?:p|div|h[1-6]|ul|ol|li|tr|table|thead|tbody)[^>]*>", "\n", t)
    t = re.sub(r"</t[dh]>\s*<t[dh][^>]*>", " | ", t)
    t = re.sub(r"</?t[dh][^>]*>", "", t)

    def keep(m):
        tag = m.group(2).lower()
        if tag in ALLOWED:
            tag = {"strong": "b", "em": "i"}.get(tag, tag)
            return "<" + m.group(1) + tag + ">"
        return ""
    t = re.sub(r"<(/?)(\w+)[^>]*>", keep, t)
    # Named entities Telegram does not know (&rarr;, &alpha;) become the characters themselves.
    t = re.sub(r"&(#?\w+);", lambda m: m.group(0) if m.group(1) in SAFE_ENTITIES else html.unescape(m.group(0)), t)
    # A bare "<" or "&" that is not part of an allowed tag or entity must be escaped for Telegram.
    t = re.sub(r"&(?!(?:lt|gt|amp|quot);)", "&amp;", t)
    t = re.sub(r"<(?!/?(?:b|i|u|s|code|pre)>)", "&lt;", t)
    lines = [ln.strip() for ln in t.split("\n")]
    return "\n".join(ln for ln in lines if ln)


def plain(text):
    return clean_html(text or "")


def main(src):
    raw = open(src, encoding="utf-8").read()
    data = json.loads(raw[raw.index("{"): raw.rstrip().rstrip(";").rindex("}") + 1])
    out = {"questions": {}, "cases": {}, "preparations": {}}
    for qid, r in data["q"].items():
        out["questions"][qid] = {"question": plain(r.get("q")), "answer_clean": clean_html(r.get("a"))}
    for cid, r in data["c"].items():
        out["cases"][cid] = {
            "title": plain(r.get("title")),
            "case_text": plain(r.get("text")),
            "sub_questions": [plain(s) for s in (r.get("sub") or [])],
            "solution_clean": clean_html(r.get("sol")),
        }
    for pid, r in data["p"].items():
        a = r.get("atlas") or {}
        out["preparations"][pid] = {
            "name": plain(r.get("name")),
            "staining": plain(r.get("staining")),
            "diagnostic_key": plain(r.get("diag")),
            "layers": clean_html(r.get("layers")),
            "exam_questions": clean_html(r.get("qa")),
            "atlas_fig": plain(a.get("fig")),
            "atlas_pointers": plain(a.get("pointers")),
            "atlas_desc": plain(a.get("desc")),
        }
    dst = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bot_data_ru.json")
    with open(dst, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("questions", len(out["questions"]), "cases", len(out["cases"]), "preparations", len(out["preparations"]))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join("..", "gistalogiya", "js", "data_ru.js"))
