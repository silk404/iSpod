"""Enable the iSpod plugin and write its settings into the Nicotine+ config (Nicotine+ must be closed).

Usage: configure.py <config> <csv folder> <library folder> <fit|320|flac> <limit GB> <True|False>
"""
import ast
import re
import sys


def main():
    path, csv_dir, library, quality, limit, autosync = sys.argv[1:7]
    with open(path, encoding="utf-8") as f:
        text = f.read()

    m = re.search(r"^(enabled = )(\[.*\])$", text, re.M)
    if m:
        enabled = ast.literal_eval(m.group(2))
        if "ispod" not in enabled:
            enabled.append("ispod")
        text = text[:m.start()] + m.group(1) + repr(enabled) + text[m.end():]

    settings = {"csv_folder": csv_dir, "library_folder": library, "min_free_gb": 5, "quality": quality,
                "max_library_gb": int(limit), "auto_sync": autosync == "True", "skip_on_ipod": True}
    line = "ispod = " + repr(settings)
    if re.search(r"^ispod = ", text, re.M):
        text = re.sub(r"^ispod = .*$", lambda _m: line, text, flags=re.M)
    else:
        text = re.sub(r"^\[plugins\]\n", lambda m2: m2.group(0) + line + "\n", text, count=1, flags=re.M)

    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


if __name__ == "__main__":
    main()
