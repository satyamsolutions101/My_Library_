#!/usr/bin/env python3
"""
MY LIBRARY - offline PDF bookshelf. One file, works on Windows, macOS and Linux.

Start it
  Windows:       double-click Library.py, or run:  python Library.py
  macOS / Linux: run in a terminal:                python3 Library.py
                 (on a Mac, double-clicking a .py file opens an editor instead;
                  use the terminal, or right-click > Open With > Python Launcher)

It starts a small private server on your own computer (127.0.0.1 only) and opens
the library in your browser. Nothing goes on the internet.

Needs only Python 3 (3.8+). No packages to install.
  - Windows: the python.org installer includes everything needed.
  - macOS:   uses the built-in Mac file chooser; tkinter is NOT needed.
  - Linux:   needs tkinter (for example: sudo apt install python3-tk).

Your books are saved in:  <your home folder>/.pdf_library/books.json
A safety copy of every PDF is kept in:  <your home folder>/.pdf_library/files
Close this window to quit the program.
"""
import json
import os
import zlib
import re
import shutil
import urllib.parse
import subprocess
import sys
import threading
import unicodedata
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DATA_DIR = os.path.join(os.path.expanduser("~"), ".pdf_library")
DATA_FILE = os.path.join(DATA_DIR, "books.json")
COPY_DIR = os.path.join(DATA_DIR, "files")   # safety copies of your PDFs
LOCK = threading.Lock()
BOOKS_PER_SHELF = 14


# ---------------------------------------------------------------- storage
def load():
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        d.setdefault("shelves", 3)
        d.setdefault("books", {})
        d.setdefault("tags", {})
        d.setdefault("ignored", [])
        if migrate(d):          # older libraries had more books per shelf
            try:
                save(d)
            except Exception:
                pass
        return d
    except Exception:
        return {"shelves": 3, "books": {}, "tags": {}, "ignored": []}


def migrate(d):
    """Move books that no longer fit on a shelf (old layout) into free slots."""
    per = BOOKS_PER_SHELF
    changed = False
    over = sorted(
        [k for k in d["books"] if int(k.split("-")[1]) >= per],
        key=lambda k: (int(k.split("-")[0]), int(k.split("-")[1])),
    )
    for k in over:
        s = int(k.split("-")[0])
        v = d["books"].pop(k)
        changed = True
        placed = False
        for sh in [s] + [x for x in range(d["shelves"]) if x != s]:
            for b in range(per):
                nk = "%d-%d" % (sh, b)
                if nk not in d["books"]:
                    d["books"][nk] = v
                    placed = True
                    break
            if placed:
                break
        if not placed:
            d["shelves"] += 1
            d["books"]["%d-0" % (d["shelves"] - 1)] = v
    return changed


def save(d):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = DATA_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    os.replace(tmp, DATA_FILE)


def ignore_book(d, b):
    """Remember a PDF the user removed, so the auto-import does not bring it back."""
    p = (b or {}).get("path")
    if p and p not in d.setdefault("ignored", []):
        d["ignored"].append(p)


def safe_name(name):
    """A file name that is allowed on Windows, macOS and Linux."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(name)).strip(" .")
    return name or "file.pdf"


def nfc(text):
    """macOS lists accented names in a different Unicode form; compare them in one form."""
    return unicodedata.normalize("NFC", str(text))


def make_copy(src):
    """Save a safety copy of the PDF inside the library folder."""
    os.makedirs(COPY_DIR, exist_ok=True)
    dst = os.path.join(COPY_DIR, uuid.uuid4().hex[:8] + "_" + safe_name(os.path.basename(src)))
    shutil.copy2(src, dst)
    return dst


def remove_copy(b):
    c = b.get("copy")
    try:
        if c and os.path.isfile(c) and os.path.abspath(c).startswith(os.path.abspath(COPY_DIR)):
            os.remove(c)
    except Exception:
        pass


def best_path(b):
    """The original file if it is still there, otherwise the safety copy."""
    if os.path.isfile(b.get("path", "")):
        return b["path"]
    c = b.get("copy")
    if c and os.path.isfile(c):
        return c
    return None


def public_state(d):
    return {
        "shelves": d["shelves"],
        "perShelf": BOOKS_PER_SHELF,
        "tags": d.get("tags", {}),
        "importFolder": os.path.basename(os.path.normpath(d["importFolder"])) or d["importFolder"] if d.get("importFolder") else "",
        "importPath": d.get("importFolder") or "",
        "importFound": bool(d.get("importFolder")) and os.path.isdir(d["importFolder"]),
        "books": {
            k: {"name": v["name"], "exists": best_path(v) is not None,
                "usingCopy": (not os.path.isfile(v.get("path", ""))) and best_path(v) is not None}
            for k, v in d["books"].items()
        },
    }


# ---------------------------------------------------------------- OS helpers
IS_WIN = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"


class ChooserError(Exception):
    """One way of showing the file / folder chooser did not work; the next one is tried."""


def _run_chooser(cmd):
    """Run a chooser program. Returns (exit code, output, errors) as UTF-8 text."""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"      # so names such as Hindi or accented ones survive the pipe
    env["PYTHONUTF8"] = "1"
    kw = {}
    if IS_WIN:
        kw["creationflags"] = 0x08000000   # CREATE_NO_WINDOW: no extra black window
    try:
        res = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", env=env, **kw)
    except OSError as e:
        raise ChooserError(str(e))
    return res.returncode, res.stdout or "", res.stderr or ""


def _tk_code(call):
    return (
        "import tkinter as tk\n"
        "from tkinter import filedialog\n"
        "r = tk.Tk(); r.withdraw()\n"
        "try:\n"
        "    r.attributes('-topmost', True)\n"
        "except Exception:\n"
        "    pass\n"
        "p = " + call + "\n"
        "print(p if isinstance(p, str) else '')\n"
    )


def _tk_choose(kind):
    """The standard Python chooser window (tkinter), run in a separate process."""
    if kind == "pdf":
        call = "filedialog.askopenfilename(title='Choose a PDF', filetypes=[('PDF files', '*.pdf')])"
    else:
        call = "filedialog.askdirectory(title='Choose a folder with PDFs', mustexist=True)"
    rc, out, err = _run_chooser([sys.executable, "-c", _tk_code(call)])
    if rc != 0:
        raise ChooserError("tkinter chooser failed: " + err.strip()[-200:])
    lines = [ln for ln in out.splitlines() if ln.strip()]
    return lines[-1] if lines else ""


def _mac_choose(kind):
    """The built-in Mac chooser (needs no tkinter)."""
    if kind == "pdf":
        pick = 'choose file with prompt "Choose a PDF" of type {"com.adobe.pdf"}'
    else:
        pick = 'choose folder with prompt "Choose a folder with PDFs"'
    rc, out, err = _run_chooser(["osascript", "-e", "tell current application to activate",
                                 "-e", "POSIX path of (" + pick + ")"])
    if rc != 0:
        if "-128" in err or "cancel" in err.lower():
            return ""                      # the user pressed Cancel
        raise ChooserError("osascript failed: " + err.strip()[-200:])
    return out.rstrip("\r\n")


def _win_choose(kind):
    """Windows' own chooser through PowerShell (used only if tkinter is missing)."""
    if kind == "pdf":
        dlg = ("$d = New-Object System.Windows.Forms.OpenFileDialog; $d.Filter = 'PDF files (*.pdf)|*.pdf'; "
               "$d.Title = 'Choose a PDF'; if ($d.ShowDialog($f) -eq 'OK') { $d.FileName }")
    else:
        dlg = ("$d = New-Object System.Windows.Forms.FolderBrowserDialog; $d.Description = 'Choose a folder with PDFs'; "
               "if ($d.ShowDialog($f) -eq 'OK') { $d.SelectedPath }")
    script = ("[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
              "Add-Type -AssemblyName System.Windows.Forms; "
              "$f = New-Object System.Windows.Forms.Form; $f.TopMost = $true; " + dlg)
    rc, out, err = _run_chooser(["powershell", "-NoProfile", "-STA", "-Command", script])
    if rc != 0:
        raise ChooserError("PowerShell chooser failed: " + err.strip()[-200:])
    return out.strip("\r\n")


def _choosers():
    if IS_MAC:
        return [_mac_choose, _tk_choose]
    if IS_WIN:
        return [_tk_choose, _win_choose]
    return [_tk_choose]


def choose(kind):
    """Show a file ('pdf') or folder ('folder') chooser. Returns the path, or '' if cancelled."""
    for fn in _choosers():
        try:
            path = fn(kind)
        except ChooserError:
            continue                       # try the next way
        return os.path.normpath(path) if path else ""
    if IS_MAC:
        raise RuntimeError("Could not open the Mac file chooser.")
    if IS_WIN:
        raise RuntimeError("Could not open the file chooser. Reinstall Python from python.org and keep 'tcl/tk and IDLE' ticked.")
    raise RuntimeError("Could not open the file chooser (is tkinter installed? try: sudo apt install python3-tk)")


def pick_pdf():
    return choose("pdf")


def pick_folder():
    return choose("folder")


def chooser_available():
    if IS_MAC and shutil.which("osascript"):
        return True
    try:
        import tkinter  # noqa: F401
        return True
    except Exception:
        pass
    return bool(IS_WIN and shutil.which("powershell"))


def open_file(path):
    if sys.platform.startswith("win"):
        os.startfile(path)  # opens in your default PDF app
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


def reveal_file(path):
    """Open the folder that contains the file, with the file selected where possible."""
    path = os.path.normpath(path)
    if sys.platform.startswith("win"):
        subprocess.Popen(["explorer", "/select,", path])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", path])
    else:
        subprocess.Popen(["xdg-open", os.path.dirname(path)])


# ---------------------------------------------------------------- smart sorting
STOP_WORDS = {"the", "and", "of", "for", "a", "an", "in", "to", "pdf", "my", "new", "final", "copy"}
_GROUP_TEXT = [
    "study studies school college class note syllabus exam test question paper lecture chapter ncert textbook course assignment tutorial lesson material education learn learning homework revision practice physics chemistry biology science math maths mathematics algebra calculus geometry history geography polity economics english hindi grammar organic formula",
    "finance bill invoice receipt tax bank statement salary payslip insurance loan invest investment money expense budget account payment electricity rent",
    "work office job resume cv report proposal contract project meeting business client presentation offer letter",
    "personal id identity passport aadhaar aadhar pan license licence certificate marksheet medical health prescription family travel ticket",
    "book novel story ebook fiction reading library handbook guide manual",
    "tech technology programming code coding python java javascript software computer data algorithm ai engineering cad",
]


def _stem(w):
    return w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w


def _tokens(text):
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", str(text)).lower()
    return [_stem(w) for w in re.findall(r"[a-z0-9]+", text) if w not in STOP_WORDS and len(w) >= 2]


GROUPS = [set(_tokens(g)) for g in _GROUP_TEXT]


def _score(tag_toks, book_toks):
    """How well a book name fits a shelf name (0 = no match)."""
    if not tag_toks or not book_toks:
        return 0
    sc = 0
    if (" " + " ".join(tag_toks) + " ") in (" " + " ".join(book_toks) + " "):
        sc += 100                       # the whole shelf name appears in the book name
    for t in tag_toks:
        if t in book_toks:
            sc += 10                    # shared word
        elif len(t) >= 4 and any(len(b) >= 4 and (b.startswith(t) or t.startswith(b)) for b in book_toks):
            sc += 6                     # similar word (e.g. program / programming)
    for g in GROUPS:                    # same topic (e.g. "notes" and "study")
        if any(x in g for x in book_toks) and any(x in g for x in tag_toks):
            sc += 4
    return sc


def sort_into_shelves(d, folder, names, ignored=None):
    """Put every PDF of `names` on the best matching shelf; the rest go to the bottom shelf."""
    per = BOOKS_PER_SHELF
    have = {os.path.normcase(v["path"]) for v in d["books"].values()}
    skip = {os.path.normcase(x) for x in (ignored or [])}   # PDFs you removed on purpose
    sigs = {book_signature(v) for v in d["books"].values()}   # same name + size = already in the library
    tagged = {int(k): _tokens(v) for k, v in d["tags"].items() if int(k) < d["shelves"] and _tokens(v)}
    counts = {}
    added = skipped = 0

    def free_slot(s):
        for b in range(per):
            if "%d-%d" % (s, b) not in d["books"]:
                return b
        return None

    def place(s, b, name, path, matched):
        nonlocal added
        try:
            copy = make_copy(path)      # safety copy, like every other book
        except Exception:
            copy = None
        d["books"]["%d-%d" % (s, b)] = {"name": name, "path": path, "copy": copy}
        c = counts.setdefault(s, [0, 0])
        c[0 if matched else 1] += 1
        added += 1

    for fn in sorted(names, key=lambda x: x.lower()):
        path = os.path.normpath(os.path.join(folder, fn))
        if os.path.normcase(path) in skip:
            continue
        if os.path.normcase(path) in have:
            skipped += 1
            continue
        try:
            sig = (nfc(fn).lower(), os.path.getsize(path))
        except OSError:
            continue
        if sig in sigs:                 # already added (for example by drag and drop)
            skipped += 1
            continue
        sigs.add(sig)
        have.add(os.path.normcase(path))
        name = os.path.splitext(fn)[0]
        toks = _tokens(name)
        cands = sorted(((_score(t, toks), s) for s, t in tagged.items()), key=lambda x: (-x[0], x[1]))
        done = False
        for sc, s in cands:
            if sc <= 0:
                break
            b = free_slot(s)
            if b is not None:
                place(s, b, name, path, True)
                done = True
                break
        if not done:                    # no match: bottom shelf (add a new one if it is full)
            s = d["shelves"] - 1
            b = free_slot(s)
            if b is None:
                d["shelves"] += 1
                s, b = d["shelves"] - 1, 0
            place(s, b, name, path, False)

    rows = [{"shelf": s, "label": d["tags"].get(str(s), ""), "matched": c[0], "fallback": c[1]}
            for s, c in sorted(counts.items())]
    return {"added": added, "skipped": skipped, "folder": os.path.basename(os.path.normpath(folder)) or folder, "rows": rows}


def run_import(d):
    """Scan the remembered import folder and add any new PDFs. None if there is no usable folder."""
    folder = d.get("importFolder")
    if not folder or not os.path.isdir(folder):
        return None
    try:
        names = [n for n in os.listdir(folder)
                 if n.lower().endswith(".pdf") and os.path.isfile(os.path.join(folder, n))]
    except OSError:
        return None
    return sort_into_shelves(d, folder, names, d.get("ignored", []))


def book_signature(b):
    """(file name, size): lets us notice the same PDF even when it comes from two different places."""
    name = nfc(b.get("origName") or os.path.basename(b.get("path", ""))).lower()
    size = b.get("size")
    if size is None:
        try:
            size = os.path.getsize(b["path"])
        except Exception:
            size = None
    return (name, size)


def _free(d, s):
    for b in range(BOOKS_PER_SHELF):
        if "%d-%d" % (s, b) not in d["books"]:
            return b
    return None


def auto_slot(d, name):
    """Best shelf for a book name (same scoring as Import folder), otherwise the bottom shelf."""
    toks = _tokens(name)
    tagged = {int(k): _tokens(v) for k, v in d["tags"].items() if int(k) < d["shelves"] and _tokens(v)}
    cands = sorted(((_score(t, toks), s) for s, t in tagged.items()), key=lambda x: (-x[0], x[1]))
    for sc, s in cands:
        if sc <= 0:
            break
        b = _free(d, s)
        if b is not None:
            return s, b
    s = d["shelves"] - 1
    b = _free(d, s)
    if b is None:                       # bottom shelf is full: add a new shelf
        d["shelves"] += 1
        s, b = d["shelves"] - 1, 0
    return s, b


def choose_slot(d, name, slot, shelf):
    """Where a dropped PDF goes: the slot it was dropped on, else that shelf, else sorted by name."""
    try:
        if slot:
            s, b = [int(x) for x in str(slot).split("-")]
            if 0 <= s < d["shelves"] and 0 <= b < BOOKS_PER_SHELF:
                if "%d-%d" % (s, b) not in d["books"]:
                    return s, b
                nb = _free(d, s)        # that slot is taken: use the next free one on the same shelf
                if nb is not None:
                    return s, nb
        elif shelf not in (None, ""):
            s = int(shelf)
            if 0 <= s < d["shelves"]:
                nb = _free(d, s)
                if nb is not None:
                    return s, nb
    except ValueError:
        pass
    return auto_slot(d, name)


# ---------------------------------------------------------------- actions
def handle(action, body):
    """Returns (ok, error_message, state)."""
    with LOCK:
        d = load()
        bid = str(body.get("id", ""))

        if action == "add":  # also used for "replace"
            path = pick_pdf()
            if not path:
                return True, "", public_state(d)  # user cancelled
            if not path.lower().endswith(".pdf"):
                return False, "Please choose a PDF file.", public_state(d)
            old = d["books"].get(bid)
            if old:
                ignore_book(d, old)
                remove_copy(old)
            try:
                copy = make_copy(path)       # safety copy, so the book still opens if the original moves
            except Exception:
                copy = None
            d["books"][bid] = {
                "name": os.path.splitext(os.path.basename(path))[0],  # book takes PDF's name
                "path": path,
                "copy": copy,
            }
            save(d)

        elif action == "open":
            b = d["books"].get(bid)
            if not b:
                return False, "This book is empty.", public_state(d)
            target = best_path(b)
            if not target:
                return False, "File not found: the original was moved or deleted and there is no saved copy. Right-click > Replace book.", public_state(d)
            open_file(target)

        elif action == "reveal":
            b = d["books"].get(bid)
            if not b:
                return False, "This book is empty.", public_state(d)
            folder = os.path.dirname(b["path"])
            target = best_path(b)
            if target:
                reveal_file(target)
            elif os.path.isdir(folder):
                open_file(folder)
            else:
                return False, "The folder no longer exists.", public_state(d)

        elif action == "rename":
            name = str(body.get("name", "")).strip()
            if bid in d["books"] and name:
                d["books"][bid]["name"] = name
                save(d)

        elif action == "delete":
            old = d["books"].pop(bid, None)
            if old:
                ignore_book(d, old)
                remove_copy(old)
            save(d)

        elif action == "shelf":
            d["shelves"] += 1
            save(d)

        elif action == "removeshelf":
            try:
                idx = int(body.get("shelf", -1))
            except Exception:
                idx = -1
            if d["shelves"] <= 1 or idx < 0 or idx >= d["shelves"]:
                return False, "Cannot remove this shelf.", public_state(d)
            nb = {}
            for k, v in d["books"].items():
                s, b = k.split("-")
                s = int(s)
                if s == idx:
                    ignore_book(d, v)
                    remove_copy(v)
                    continue
                nb["%d-%s" % (s - 1 if s > idx else s, b)] = v
            nt = {}
            for t, v in d["tags"].items():
                n = int(t)
                if n < idx:
                    nt[str(n)] = v
                elif n > idx:
                    nt[str(n - 1)] = v
            d["books"], d["tags"] = nb, nt
            d["shelves"] -= 1
            save(d)

        elif action == "move":  # drag a book onto any slot on any shelf (swap if it is taken)
            a, b = str(body.get("from", "")), str(body.get("to", ""))
            try:
                sb, bb = [int(x) for x in b.split("-")]
                slot_ok = 0 <= sb < d["shelves"] and 0 <= bb < BOOKS_PER_SHELF
            except ValueError:
                slot_ok = False
            if a != b and a in d["books"] and slot_ok:
                va, vb = d["books"].pop(a), d["books"].pop(b, None)
                d["books"][b] = va
                if vb is not None:
                    d["books"][a] = vb
                save(d)

        elif action == "importfolder":
            folder = pick_folder()
            if not folder:
                return True, "", public_state(d)  # cancelled
            d["importFolder"] = folder        # remembered until you pick another folder
            d["ignored"] = []                 # a fresh choice brings every PDF of the folder back
            summary = run_import(d)
            save(d)
            st = public_state(d)
            st["importSummary"] = summary
            return True, "", st

        elif action == "syncimport":          # runs every time the page opens
            summary = run_import(d)
            if summary and summary["added"]:
                save(d)
            st = public_state(d)
            st["importSummary"] = summary
            return True, "", st

        elif action == "tag":  # name tag for a shelf (empty text removes it)
            idx = str(body.get("shelf", ""))
            text = str(body.get("name", "")).strip()[:60]
            if idx.isdigit():
                if text:
                    d["tags"][idx] = text
                else:
                    d["tags"].pop(idx, None)
                save(d)

        return True, "", public_state(d)


# ---------------------------------------------------------------- web page
PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>MY LIBRARY</title>
<style>
  :root{ --wall:#2b1d14; --wood:#7a4a26; --wood-dark:#4e2e16; --wood-light:#9b6234; --cream:#f3e6cf; }
  *{box-sizing:border-box}
  body{ margin:0; min-height:100vh; font-family:Georgia,"Times New Roman",serif; color:var(--cream);
    background:radial-gradient(ellipse at top,#4a3222 0%,var(--wall) 70%); }
  header{text-align:center;padding:28px 16px 8px}
  header h1{margin:0;font-size:2rem;letter-spacing:2px}
  header p{margin:6px 0 0;opacity:.7;font-size:.95rem}
  .rack{ max-width:1200px;margin:20px auto 40px;padding:18px 22px 26px;
    background:linear-gradient(90deg,var(--wood-dark),var(--wood) 6%,var(--wood) 94%,var(--wood-dark));
    border:6px solid var(--wood-dark);border-radius:8px;
    box-shadow:0 20px 50px rgba(0,0,0,.6), inset 0 0 40px rgba(0,0,0,.45); }
  .shelf{margin-bottom:10px}
  .books{ display:flex;align-items:flex-end;gap:3px;height:236px;padding:0 10px;
    background:linear-gradient(#1e130b,#2c1b0f); box-shadow:inset 0 8px 18px rgba(0,0,0,.7);
    overflow-x:auto;overflow-y:hidden; }
  .plank{ height:16px;border-radius:2px;
    background:linear-gradient(var(--wood-light),var(--wood) 60%,var(--wood-dark));
    box-shadow:0 6px 10px rgba(0,0,0,.55); }
  .book{ flex:0 0 auto;width:48px;border:none;cursor:pointer;position:relative;
    border-radius:3px 3px 1px 1px;padding:0;color:#fff; font-family:Georgia,serif;font-weight:bold;
    display:flex;align-items:center;justify-content:center;
    box-shadow:inset 3px 0 5px rgba(255,255,255,.18), inset -3px 0 6px rgba(0,0,0,.35), 2px 0 4px rgba(0,0,0,.5);
    transition:transform .15s ease; text-shadow:0 1px 2px rgba(0,0,0,.6); }
  .book::before,.book::after{ content:"";position:absolute;left:0;right:0;height:4px;background:rgba(255,215,130,.55); }
  .book::before{top:8px}.book::after{bottom:8px}
  .book:hover{transform:translateY(-12px)}
  .book .label{ writing-mode:vertical-rl;text-orientation:mixed; overflow:hidden;overflow-wrap:anywhere;
    word-break:break-word; text-align:center;line-height:1.15;font-size:15px;display:block; }
  .book.empty{opacity:.55;border:1px dashed rgba(255,255,255,.45);background:transparent!important;box-shadow:none}
  .book.empty::before,.book.empty::after{display:none}
  .book.empty .label{font-weight:normal;font-style:italic;font-size:13px}
  .book.missing{filter:grayscale(.8);opacity:.7}
  .tag{ display:inline-block;margin:0 0 0 12px;padding:4px 16px;border-radius:4px;cursor:pointer;
    font-family:Georgia,serif;font-size:14px;font-weight:bold;letter-spacing:.5px;max-width:90%;
    white-space:nowrap;overflow:hidden;text-overflow:ellipsis;
    background:linear-gradient(#e8cf8a,#b8913d);color:#3a2610;border:1px solid #7a5a1e;
    box-shadow:0 2px 4px rgba(0,0,0,.5), inset 0 1px 0 rgba(255,255,255,.5); }
  .tag:hover{filter:brightness(1.08)}
  .tag.empty{ background:rgba(0,0,0,.3);color:#fff;border:1px dashed rgba(255,255,255,.7);
    opacity:.95;box-shadow:none;font-weight:bold;font-style:normal }
  .tag.empty:hover{background:rgba(0,0,0,.5)}
  .shelfhead{display:flex;align-items:center;gap:8px;margin-bottom:6px}
  .rmshelf{margin-left:auto;margin-right:10px;background:rgba(0,0,0,.3);color:#fff;border:1px solid rgba(255,255,255,.45);
    border-radius:4px;padding:3px 10px;font-size:12px;font-family:inherit;cursor:pointer}
  .rmshelf:hover{background:#8a2a2a}
  .bookswrap{position:relative}
  .decor{flex:0 0 auto;align-self:flex-end;margin-left:auto;margin-right:6px;line-height:0}
  .decor svg{display:block;overflow:visible}
  .decor.plant .leaves{transform-origin:45px 100px;animation:sway 7s ease-in-out infinite}
  @keyframes sway{0%,100%{transform:rotate(-1.6deg)}50%{transform:rotate(1.6deg)}}
  .decor.lamp{cursor:pointer}
  .decor.lamp .shade{fill:#ffe7a8;transition:fill .3s}
  .decor.lamp .bulb{fill:#fffdf0;transition:fill .3s}
  .decor.lamp.off .shade{fill:#a39371}
  .decor.lamp.off .bulb{fill:#b9b092}
  .lampglow{position:absolute;inset:0;pointer-events:none;mix-blend-mode:screen;transition:opacity .35s;
    background:radial-gradient(ellipse 460px 230px at calc(100% - 55px) 52%,
      rgba(255,243,208,.62) 0%, rgba(255,230,170,.30) 38%, rgba(255,222,150,0) 75%)}
  .lampglow.off{opacity:0}
  .book.dragging{opacity:.35}
  .book.dropok{outline:2px dashed #ffd479;outline-offset:2px;transform:translateY(-8px)}
  .books.dropshelf{box-shadow:inset 0 0 0 3px #ffd479, inset 0 8px 18px rgba(0,0,0,.7)}
  body.filedrag .rack{outline:3px dashed #ffd479;outline-offset:6px}
  body.filedrag::after{content:"Drop PDF files on a slot or a shelf, or anywhere to sort them automatically";
    position:fixed;top:12px;left:50%;transform:translateX(-50%);background:rgba(0,0,0,.88);color:#ffd479;
    padding:8px 18px;border-radius:20px;z-index:80;font-size:14px;pointer-events:none}
  .toolbar{text-align:center;margin-top:12px}
  .searchbar{display:flex;align-items:center;justify-content:center;gap:10px;flex-wrap:wrap;
    width:max-content;max-width:94%;margin:18px auto 0;padding:10px 18px;border-radius:30px;
    background:rgba(30,19,11,.94);border:2px solid var(--wood-light);box-shadow:0 8px 24px rgba(0,0,0,.6)}
  .searchbar input{width:min(380px,60vw);padding:9px 16px;border-radius:20px;border:2px solid var(--wood-light);
    background:#1e130b;color:var(--cream);font-size:15px;font-family:inherit}
  .searchbar input:focus{outline:none;border-color:#ffd479}
  .searchbar button{background:var(--wood);color:var(--cream);border:2px solid var(--wood-light);border-radius:20px;
    padding:7px 14px;cursor:pointer;font-family:inherit;font-size:14px}
  .searchbar button:hover{background:var(--wood-light)}
  #searchInfo{font-size:13px;color:#ffd479}
  #searchInfo.none{color:#ff9d8a}
  .rack.searching .book:not(.found):not(.empty){opacity:.45}
  .book.found,.book.found:hover{transform:translateY(-24px);z-index:2;outline:2px solid #ffd479;outline-offset:1px;
    box-shadow:inset 3px 0 5px rgba(255,255,255,.18), inset -3px 0 6px rgba(0,0,0,.35), 0 0 16px 4px rgba(255,212,121,.8)}
  .folderinfo{margin-top:10px;font-size:14px;opacity:.9}
  .folderinfo b{color:#ffd479}
  button.btn{ background:var(--wood);color:var(--cream);border:2px solid var(--wood-light);
    padding:9px 18px;border-radius:6px;cursor:pointer;font-size:14px;font-family:inherit;margin:4px; }
  button.btn:hover{background:var(--wood-light)}
  #ctx{ position:fixed;display:none;z-index:50;min-width:220px;padding:6px; background:#2f2016;
    border:2px solid var(--wood-light);border-radius:8px; box-shadow:0 10px 30px #000a; }
  #ctx .head{padding:6px 10px;font-size:12px;opacity:.65;max-width:260px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  #ctx button{ display:block;width:100%;text-align:left;background:none;border:none;color:var(--cream);
    padding:9px 12px;font-size:14px;font-family:inherit;border-radius:5px;cursor:pointer; }
  #ctx button:hover{background:var(--wood)}
  #ctx button.danger:hover{background:#8a2a2a}
  .overlay{position:fixed;inset:0;background:rgba(0,0,0,.7);display:none;align-items:center;justify-content:center;z-index:60}
  .overlay.show{display:flex}
  .dialog{ background:#2f2016;border:3px solid var(--wood-light);border-radius:10px;padding:22px 26px;
    width:min(460px,92vw);text-align:center;box-shadow:0 20px 60px #000; }
  .dialog h2{margin:0 0 10px;font-size:1.15rem}
  .dialog input[type=text]{ width:100%;padding:10px;font-size:15px;border-radius:6px;border:2px solid var(--wood-light);
    background:#1e130b;color:var(--cream);font-family:inherit;margin-bottom:14px; }
  .toast{ position:fixed;bottom:22px;left:50%;transform:translateX(-50%);background:#000c;padding:10px 18px;
    border-radius:20px;display:none;z-index:70;font-size:14px;max-width:90vw;text-align:center }
  #peek{position:fixed;z-index:150;width:250px;background:linear-gradient(#3a281b,#2b1d14);border:1px solid #c9a24a;
    border-radius:10px;box-shadow:0 12px 34px #000b;padding:10px;display:none;pointer-events:none;color:#f3e6d0}
  #peek.show{display:block}
  #peek .pv{height:300px;overflow:hidden;border-radius:4px;background:#222;display:flex;align-items:center;justify-content:center;
    color:#b9a88e;font-size:13px;position:relative}
  #peek .pv iframe{width:100%;height:100%;border:0;background:#fff;pointer-events:none}
  #peek .pn{font-weight:bold;font-size:14px;margin-top:9px;overflow-wrap:anywhere}
  #peek .pm{font-size:12.5px;color:#d9c7a6;margin-top:3px}
  #peek .pw{font-size:12px;color:#ffd479;margin-top:3px}
</style>
</head>
<body>
<header>
  <h1>📚 MY LIBRARY</h1>
  <p>Click an empty book to add a PDF. Click a book to open it. Right-click a book for more options. Click a shelf label to name the shelf. Drag a book to move it on its shelf. Import folder auto-sorts a folder and re-checks it every time you open this page. Scroll to the bottom to search for a book. Drag books between shelves, or drop PDF files onto the shelves to add them. Hover a book to preview its first page, page count and file name. (v14)</p>
</header>
<div class="rack" id="rack"></div>
<div class="searchbar">
  <input id="searchInput" type="search" placeholder="🔍 Search a book by name..." autocomplete="off">
  <button id="searchClear" hidden>✕ Clear</button>
  <span id="searchInfo"></span>
</div>
<div class="toolbar"><button class="btn" id="addShelf">+ Add shelf</button> <button class="btn" id="importFolder">📁 Import folder</button><div id="folderInfo" class="folderinfo"></div></div>

<div id="ctx">
  <div class="head" id="ctxHead"></div>
  <button id="cReplace">🔄 Replace book (PDF)</button>
  <button id="cRename">✏️ Rename book</button>
  <button id="cLocation">📂 Open file location</button>
  <button id="cDelete" class="danger">🗑 Delete book</button>
</div>

<div class="overlay" id="renameBox">
  <div class="dialog">
    <h2 id="renameTitle">Rename book</h2>
    <input type="text" id="renameInput" maxlength="200">
    <button class="btn" id="renameOk">Save</button>
    <button class="btn" id="renameCancel">Cancel</button>
  </div>
</div>
<div class="overlay" id="importBox">
  <div class="dialog" style="max-height:80vh;overflow:auto">
    <h2>Folder imported</h2>
    <div id="importText"></div>
    <button class="btn" id="importClose">OK</button>
  </div>
</div>
<div class="toast" id="toast"></div>

<script>
(function(){
  const COLORS = ["#8c2f39","#2f5d8c","#3f7d4e","#7a5a2a","#5b3a7a","#a8572a","#2a6f78","#6b2d4e","#4a4a7c","#7d6b1f"];
  const rack = document.getElementById("rack");
  const ctx = document.getElementById("ctx");
  let state = {shelves:3, perShelf:14, books:{}, tags:{}};
  let renameTarget = {kind:"book"};
  let currentId = null;

  function toast(msg){
    const t = document.getElementById("toast");
    t.textContent = msg; t.style.display = "block";
    clearTimeout(toast.t); toast.t = setTimeout(() => t.style.display = "none", 3500);
  }
  async function api(action, body){
    try{
      const r = await fetch("/api/" + action, {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify(body || {})});
      const j = await r.json();
      if(j.state){ state = j.state; render(); }
      if(!j.ok && j.error) toast(j.error);
      return j;
    }catch(e){ toast("Cannot reach the library program. Is the Library.py window still open?"); return {ok:false}; }
  }

  function fitLabel(label, bookHeight){
    const maxH = bookHeight - 50, maxW = 38;   // keep clear of the gold bands
    label.style.height = maxH + "px"; label.style.width = "auto"; label.style.maxWidth = maxW + "px";
    label.style.lineHeight = "1.1";
    let size = 15; label.style.fontSize = size + "px";
    while(size > 6 && (label.scrollHeight > label.clientHeight + 1 || label.scrollWidth > maxW + 1)){
      size -= 0.5; label.style.fontSize = size + "px";
    }
  }

  let dragId = null;
  /* ---------- drop PDF files from your computer ---------- */
  function isFileDrag(e){ const t = e.dataTransfer && e.dataTransfer.types; return !!t && Array.from(t).includes("Files") && !dragId; }
  function endFileDrag(){
    document.body.classList.remove("filedrag");
    document.querySelectorAll(".books.dropshelf").forEach(x => x.classList.remove("dropshelf"));
  }
  function attachShelfDrop(el, s){      // dropping on a shelf (not on a particular book) uses its first free slot
    el.addEventListener("dragover", e => { if(isFileDrag(e)){ e.preventDefault(); e.dataTransfer.dropEffect = "copy"; el.classList.add("dropshelf"); } });
    el.addEventListener("dragleave", e => { if(!el.contains(e.relatedTarget)) el.classList.remove("dropshelf"); });
    el.addEventListener("drop", e => {
      if(!isFileDrag(e)) return;
      e.preventDefault(); e.stopPropagation(); endFileDrag();
      dropFiles(Array.from(e.dataTransfer.files), {shelf: s});
    });
  }
  document.addEventListener("dragenter", e => { if(isFileDrag(e)) document.body.classList.add("filedrag"); });
  document.addEventListener("dragleave", e => { if(!e.relatedTarget) endFileDrag(); });
  document.addEventListener("dragover", e => { if(isFileDrag(e)) e.preventDefault(); });   // otherwise the browser would open the PDF
  document.addEventListener("drop", e => {      // dropped anywhere else: sorted automatically by name
    if(!isFileDrag(e)) return;
    e.preventDefault(); endFileDrag();
    dropFiles(Array.from(e.dataTransfer.files), null);
  });
  function dropSummary(added, dup, failed, name, shelf){
    const parts = [];
    if(added === 1 && name) parts.push("Added \"" + name + "\" to shelf " + (shelf + 1));
    else if(added) parts.push("Added " + added + " PDFs");
    if(dup) parts.push(dup + " already in your library");
    if(failed) parts.push(failed + " could not be added");
    return parts.join(". ") || "Nothing was added.";
  }

  function moveBook(a, b){ api("move", {from: a, to: b}); }

  async function dropFiles(files, target){
    const pdfs = files.filter(f => /\.pdf$/i.test(f.name) || f.type === "application/pdf");
    if(!pdfs.length){ toast("Only PDF files can be added."); return; }
    toast("Adding " + pdfs.length + " PDF" + (pdfs.length > 1 ? "s" : "") + "...");
    let added = 0, dup = 0, failed = 0, lastName = "", lastShelf = 0;
    for(const f of pdfs){
      const hdr = {"Content-Type": "application/pdf", "X-Filename": encodeURIComponent(f.name)};
      if(target && target.slot) hdr["X-Slot"] = target.slot;
      else if(target && target.shelf !== undefined) hdr["X-Shelf"] = String(target.shelf);
      try{
        const r = await fetch("/api/upload", {method: "POST", headers: hdr, body: f});
        const j = await r.json();
        if(j.state) state = j.state;
        if(j.ok && j.duplicate) dup++;
        else if(j.ok){ added++; lastName = j.name; lastShelf = j.shelf; }
        else failed++;
      }catch(e){ failed++; }
    }
    render();
    toast(dropSummary(added, dup, failed, lastName, lastShelf));
  }

  /* ---------- decorations: indoor plant (top shelf) and warm lamp (2nd shelf) ---------- */
  const PLANT_SVG =
    '<svg viewBox="0 0 90 140" width="90" height="140" aria-hidden="true">' +
    '<g class="leaves">' +
    '<path d="M45 100 C40 72 28 56 18 40 C36 48 47 72 45 100Z" fill="#3b8a4c"/>' +
    '<path d="M45 100 C50 68 62 52 74 36 C58 46 46 72 45 100Z" fill="#2f7541"/>' +
    '<path d="M45 100 C41 72 41 42 45 16 C53 42 53 72 45 100Z" fill="#4aa05c"/>' +
    '<path d="M45 100 C32 88 14 82 5 70 C24 69 38 83 45 100Z" fill="#2f7541"/>' +
    '<path d="M45 100 C58 88 76 82 85 70 C66 69 52 83 45 100Z" fill="#3b8a4c"/>' +
    '</g>' +
    '<ellipse cx="45" cy="100" rx="25" ry="4" fill="#3b2614"/>' +
    '<path d="M20 98 H70 a3 3 0 0 1 3 3 v6 H17 v-6 a3 3 0 0 1 3 -3Z" fill="#cf8250"/>' +
    '<path d="M21 108 H69 L63 138 a4 4 0 0 1 -4 3 H31 a4 4 0 0 1 -4 -3Z" fill="#b5653a"/>' +
    '<path d="M25 110 H34 L33 138 H29Z" fill="#fff" opacity=".12"/>' +
    '</svg>';
  const LAMP_SVG =
    '<svg viewBox="0 0 90 150" width="90" height="150" aria-hidden="true">' +
    '<ellipse cx="45" cy="144" rx="24" ry="6" fill="#4a2f18"/>' +
    '<rect x="42" y="74" width="6" height="68" rx="2" fill="#9a7440"/>' +
    '<circle cx="45" cy="74" r="6" class="bulb"/>' +
    '<path d="M19 74 L71 74 L59 26 L31 26Z" class="shade"/>' +
    '<path d="M31 26 L59 26 L59 22 L31 22Z" fill="#7a5a2c"/>' +
    '<path d="M19 74 H71 V78 H19Z" fill="#7a5a2c"/>' +
    '</svg>';
  let lampOn = true;
  try{ lampOn = localStorage.getItem("lampOn") !== "0"; }catch(e){}
  function makeDecor(kind){
    const d = document.createElement("div");
    d.className = "decor " + kind;
    if(kind === "plant"){ d.innerHTML = PLANT_SVG; d.title = "Indoor plant"; }
    else {
      d.innerHTML = LAMP_SVG;
      d.title = "Click to switch the lamp on/off";
      d.classList.toggle("off", !lampOn);
      d.addEventListener("click", () => {
        lampOn = !lampOn;
        try{ localStorage.setItem("lampOn", lampOn ? "1" : "0"); }catch(e){}
        document.querySelectorAll(".decor.lamp").forEach(x => x.classList.toggle("off", !lampOn));
        document.querySelectorAll(".lampglow").forEach(x => x.classList.toggle("off", !lampOn));
      });
    }
    return d;
  }

  function renderFolderInfo(){
    const el = document.getElementById("folderInfo");
    if(!el) return;
    el.textContent = "";
    if(!state.importFolder){ el.textContent = "📂 No import folder chosen yet. Click \"Import folder\" to pick one."; return; }
    el.appendChild(document.createTextNode("📂 Auto-import folder: "));
    const b = document.createElement("b"); b.textContent = state.importFolder; el.appendChild(b);
    el.title = state.importPath || "";
    el.appendChild(document.createTextNode(state.importFound ? "  (checked every time this page opens)" : "  (folder not found: it was moved or deleted)"));
  }

  /* ---------- search: matching books pop out of their shelf ---------- */
  const searchInput = document.getElementById("searchInput");
  const searchInfo = document.getElementById("searchInfo");
  let searchPos = -1;
  const normName = s => String(s).toLowerCase().replace(/[_\-.]+/g, " ");
  function applySearch(){
    const words = normName(searchInput.value).trim().split(/\s+/).filter(Boolean);
    let count = 0;
    rack.classList.toggle("searching", words.length > 0);
    rack.querySelectorAll(".book").forEach(btn => {
      const n = btn.dataset.name ? normName(btn.dataset.name) : "";
      const hit = words.length > 0 && n !== "" && words.every(w => n.includes(w));
      btn.classList.toggle("found", hit);
      if(hit) count++;
    });
    searchInfo.textContent = !words.length ? "" : !count ? "No book found"
      : count + " book" + (count > 1 ? "s" : "") + " found" + (count > 1 ? " (press Enter to jump to the next)" : "");
    searchInfo.classList.toggle("none", words.length > 0 && !count);
    document.getElementById("searchClear").hidden = !words.length;
  }
  searchInput.addEventListener("input", () => { searchPos = -1; applySearch(); });
  searchInput.addEventListener("keydown", e => {
    if(e.key === "Enter"){
      const hits = Array.from(rack.querySelectorAll(".book.found"));
      if(!hits.length) return;
      searchPos = (searchPos + 1) % hits.length;
      hits[searchPos].scrollIntoView({behavior: "smooth", block: "center", inline: "center"});
    }else if(e.key === "Escape"){ searchInput.value = ""; applySearch(); }
  });
  document.getElementById("searchClear").onclick = () => { searchInput.value = ""; applySearch(); searchInput.focus(); };

  /* ---------- hover preview: cover page, page count, full file name ---------- */
  const CAN_HOVER = window.matchMedia("(hover: hover)").matches;
  const peek = document.createElement("div"); peek.id = "peek"; document.body.appendChild(peek);
  let peekTimer = null, peekTok = 0;
  function hidePeek(){ clearTimeout(peekTimer); peekTok++; peek.classList.remove("show"); peek.innerHTML = ""; }
  function fmtSize(n){ return n >= 1048576 ? (n / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1024)) + " KB"; }
  function showPeek(btn, id){
    const tok = ++peekTok;
    fetch("/api/info?id=" + encodeURIComponent(id)).then(r => r.json()).then(info => {
      if(tok !== peekTok || !info || !info.ok || !info.exists) return;
      peek.innerHTML = "";
      const pv = document.createElement("div"); pv.className = "pv"; pv.textContent = "Loading cover...";
      if(info.single) pv.style.height = Math.round(Math.min(340, Math.max(120, 228 / info.aspect))) + "px";
      const fr = document.createElement("iframe"); fr.tabIndex = -1;
      fr.addEventListener("load", () => { if(tok === peekTok) pv.firstChild && pv.firstChild.nodeType === 3 && pv.removeChild(pv.firstChild); });
      fr.src = info.single
        ? "/api/pdf?id=" + encodeURIComponent(id) + "&first=1&n=" + Date.now() + "#page=1&toolbar=0&navpanes=0&scrollbar=0&view=Fit"
        : "/api/pdf?id=" + encodeURIComponent(id) + "&n=" + Date.now() + "#page=1&toolbar=0&navpanes=0&scrollbar=0&view=FitH";
      pv.appendChild(fr);
      const pn = document.createElement("div"); pn.className = "pn"; pn.textContent = info.fileName;
      const pm = document.createElement("div"); pm.className = "pm";
      pm.textContent = (info.pages ? info.pages + (info.pages === 1 ? " page" : " pages") : "Pages: unknown") + "  ·  " + fmtSize(info.size);
      peek.append(pv, pn, pm);
      if(info.name + ".pdf" !== info.fileName && info.name !== info.fileName.replace(/\.pdf$/i, "")){
        const bn = document.createElement("div"); bn.className = "pm"; bn.textContent = "Book name: " + info.name; peek.appendChild(bn);
      }
      if(info.usingCopy){ const w = document.createElement("div"); w.className = "pw"; w.textContent = "Original moved - showing the saved copy"; peek.appendChild(w); }
      peek.classList.add("show");
      const r = btn.getBoundingClientRect(), pw = peek.offsetWidth, ph = peek.offsetHeight;
      let left = r.right + 12; if(left + pw > window.innerWidth - 8) left = Math.max(8, r.left - pw - 12);
      let top = Math.min(Math.max(8, r.top - 20), Math.max(8, window.innerHeight - ph - 8));
      peek.style.left = left + "px"; peek.style.top = top + "px";
    }).catch(() => {});
  }
  document.addEventListener("dragstart", hidePeek, true);
  window.addEventListener("scroll", hidePeek, true);
  window.addEventListener("blur", hidePeek);

  function render(){
    renderFolderInfo();
    rack.innerHTML = "";
    for(let s = 0; s < state.shelves; s++){
      const shelf = document.createElement("div"); shelf.className = "shelf";
      const tagText = (state.tags || {})[String(s)] || "";
      const tag = document.createElement("button");
      tag.className = "tag" + (tagText ? "" : " empty");
      tag.textContent = tagText || "+ Add name tag";
      tag.title = "Click to " + (tagText ? "edit" : "add") + " this shelf's name tag";
      tag.addEventListener("click", () => openShelfTag(s));
      const books = document.createElement("div"); books.className = "books"; attachShelfDrop(books, s);
      for(let b = 0; b < state.perShelf; b++){
        const id = s + "-" + b, data = state.books[id];
        const btn = document.createElement("button");
        btn.className = "book" + (data ? "" : " empty") + (data && !data.exists ? " missing" : "");
        const seed = (s * 31 + b * 17) % 97;
        btn.style.background = COLORS[seed % COLORS.length];
        const h = data ? 150 + (seed % 45) : 150;
        btn.style.height = h + "px"; btn.dataset.h = h; btn.dataset.name = data ? data.name : "";
        const label = document.createElement("span"); label.className = "label";
        label.textContent = data ? data.name : "Empty";
        btn.appendChild(label);
        const showsPeek = !!(data && data.exists && CAN_HOVER);
        btn.title = showsPeek ? "" : data ? data.name + (!data.exists ? " (file not found)" : data.usingCopy ? " (original moved - opens the saved copy)" : "") : "Click to add a PDF";
        if(showsPeek){
          btn.addEventListener("mouseenter", () => { hidePeek(); peekTimer = setTimeout(() => showPeek(btn, id), 350); });
          btn.addEventListener("mouseleave", hidePeek);
          btn.addEventListener("mousedown", hidePeek);
          btn.addEventListener("contextmenu", hidePeek);
        }
        btn.addEventListener("click", () => onLeft(id));
        btn.addEventListener("contextmenu", e => onRight(e, id));
        if(data){
          btn.draggable = true;
          btn.addEventListener("dragstart", e => {
            dragId = id; hideCtx();
            e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", id);
            setTimeout(() => btn.classList.add("dragging"), 0);
          });
          btn.addEventListener("dragend", () => {
            dragId = null; btn.classList.remove("dragging");
            document.querySelectorAll(".book.dropok").forEach(x => x.classList.remove("dropok"));
          });
        }
        btn.addEventListener("dragover", e => {
          if(isFileDrag(e)){ e.preventDefault(); e.dataTransfer.dropEffect = "copy"; btn.classList.add("dropok"); }
          else if(dragId && dragId !== id){ e.preventDefault(); e.dataTransfer.dropEffect = "move"; btn.classList.add("dropok"); }
        });
        btn.addEventListener("dragleave", () => btn.classList.remove("dropok"));
        btn.addEventListener("drop", e => {
          e.preventDefault(); e.stopPropagation(); btn.classList.remove("dropok"); endFileDrag();
          if(isFileDrag(e)){ dropFiles(Array.from(e.dataTransfer.files), {slot: id}); }
          else if(dragId && dragId !== id){ const from = dragId; dragId = null; moveBook(from, id); }   // any shelf
        });
        books.appendChild(btn);
      }
      const plank = document.createElement("div"); plank.className = "plank";
      const head = document.createElement("div"); head.className = "shelfhead"; head.appendChild(tag);
      if(state.shelves > 1){
        const rm = document.createElement("button"); rm.className = "rmshelf"; rm.textContent = "🗑 Remove shelf";
        rm.title = "Remove this shelf";
        rm.addEventListener("click", () => {
          const n = Object.keys(state.books).filter(k => parseInt(k.split("-")[0], 10) === s).length;
          const label = tagText ? ' "' + tagText + '"' : "";
          const msg = n ? "Remove shelf " + (s + 1) + label + " and its " + n + " book(s) from the library? Your original PDF files are not touched."
                        : "Remove empty shelf " + (s + 1) + label + "?";
          if(confirm(msg)) api("removeshelf", {shelf: s});
        });
        head.appendChild(rm);
      }
      const wrap = document.createElement("div"); wrap.className = "bookswrap"; wrap.appendChild(books);
      if(s === 0) books.appendChild(makeDecor("plant"));
      if(s === 1){
        books.appendChild(makeDecor("lamp"));
        const g = document.createElement("div"); g.className = "lampglow" + (lampOn ? "" : " off"); wrap.appendChild(g);
      }
      shelf.append(head, wrap, plank); rack.appendChild(shelf);
    }
    applySearch();
    requestAnimationFrame(() => {
      rack.querySelectorAll(".book:not(.empty)").forEach(btn => fitLabel(btn.querySelector(".label"), parseInt(btn.dataset.h, 10)));
    });
  }

  function onLeft(id){
    hideCtx(); currentId = id;
    if(state.books[id]) api("open", {id});
    else { toast("Choose your PDF in the window that opens..."); api("add", {id}); }
  }
  function onRight(e, id){
    e.preventDefault();
    if(!state.books[id]){ hideCtx(); return; }
    currentId = id;
    document.getElementById("ctxHead").textContent = state.books[id].name;
    ctx.style.display = "block";
    ctx.style.left = Math.min(e.clientX, innerWidth - ctx.offsetWidth - 8) + "px";
    ctx.style.top  = Math.min(e.clientY, innerHeight - ctx.offsetHeight - 8) + "px";
  }
  function hideCtx(){ ctx.style.display = "none"; }
  document.addEventListener("click", e => { if(!ctx.contains(e.target)) hideCtx(); });
  document.addEventListener("keydown", e => { if(e.key === "Escape"){ hideCtx(); renameBox.classList.remove("show"); } });
  window.addEventListener("resize", () => { hideCtx(); render(); });

  document.getElementById("cReplace").onclick = () => { hideCtx(); toast("Choose the new PDF in the window that opens..."); api("add", {id: currentId}); };
  document.getElementById("cLocation").onclick = () => { hideCtx(); api("reveal", {id: currentId}); };
  document.getElementById("cDelete").onclick = () => {
    hideCtx();
    if(confirm('Delete "' + state.books[currentId].name + '" from the library? Your original PDF file is not touched.')) api("delete", {id: currentId});
  };

  const renameBox = document.getElementById("renameBox");
  const renameInput = document.getElementById("renameInput");
  document.getElementById("cRename").onclick = () => {
    hideCtx(); renameTarget = {kind:"book"};
    document.getElementById("renameTitle").textContent = "Rename book";
    renameInput.value = state.books[currentId].name; renameBox.classList.add("show");
    setTimeout(() => { renameInput.focus(); renameInput.select(); }, 30);
  };
  function openShelfTag(s){
    hideCtx(); renameTarget = {kind:"shelf", index:s};
    document.getElementById("renameTitle").textContent = "Name tag for shelf " + (s + 1);
    renameInput.value = (state.tags || {})[String(s)] || ""; renameBox.classList.add("show");
    setTimeout(() => { renameInput.focus(); renameInput.select(); }, 30);
  }

  async function doRename(){
    const v = renameInput.value.trim();
    if(renameTarget.kind === "shelf"){
      renameBox.classList.remove("show");
      api("tag", {shelf: renameTarget.index, name: v});   // empty text removes the tag
      return;
    }
    if(!v){ toast("Name cannot be empty."); return; }
    renameBox.classList.remove("show");
    api("rename", {id: currentId, name: v});
  }
  document.getElementById("renameOk").onclick = doRename;
  renameInput.addEventListener("keydown", e => { if(e.key === "Enter") doRename(); });
  document.getElementById("renameCancel").onclick = () => renameBox.classList.remove("show");
  /* ---------- import a whole folder ---------- */
  function showImportSummary(sm){
    const list = document.getElementById("importText");
    list.innerHTML = "";
    const add = (txt, bold) => { const p = document.createElement("p"); p.textContent = txt; p.style.margin = "0 0 8px"; p.style.textAlign = "left"; if(bold) p.style.fontWeight = "bold"; list.appendChild(p); };
    if(!sm.added) add("No new PDFs were found in this folder.", true);
    else add("Added " + sm.added + " PDF" + (sm.added > 1 ? "s" : "") + " from \"" + sm.folder + "\":", true);
    sm.rows.forEach(r => {
      const parts = [];
      if(r.matched) parts.push(r.matched + " sorted by name");
      if(r.fallback) parts.push(r.fallback + " with no match, placed on this shelf");
      add("\u2022 Shelf " + (r.shelf + 1) + (r.label ? " (" + r.label + ")" : "") + ": " + parts.join(", "));
    });
    if(sm.skipped) add(sm.skipped + " already in your library, skipped.");
    document.getElementById("importBox").classList.add("show");
  }
  document.getElementById("importClose").onclick = () => document.getElementById("importBox").classList.remove("show");
  document.getElementById("importFolder").onclick = async () => {
    toast("Choose a folder in the window that opens...");
    const j = await api("importfolder", {});
    if(j && j.state && j.state.importSummary) showImportSummary(j.state.importSummary);
  };
  document.getElementById("addShelf").onclick = () => api("shelf");

  fetch("/api/state").then(r => r.json()).then(async j => {
    state = j; render();
    if(state.importFolder){               // re-scan the remembered folder on every open / refresh
      const r = await api("syncimport", {});
      const sm = r && r.state && r.state.importSummary;
      if(sm && sm.added) toast("Imported " + sm.added + " new PDF" + (sm.added > 1 ? "s" : "") + " from \"" + sm.folder + "\"");
    }
  }).catch(() => { render(); toast("Cannot reach the library program."); });
})();
</script>
</body>
</html>
"""


# ---------------------------------------------------------------- server
_PAGES_CACHE = {}

# ---- first page only: build a tiny PDF that contains just page 1 (used for the hover preview) ----
_WS = " \t\r\n\f\0"
_NAME_RE = re.compile(r"/[^\s/<>\[\]()%]*")
_REF_RE = re.compile(r"(\d+)\s+\d+\s+R(?![A-Za-z0-9])")


def _skip_string(t, i):
    depth, n = 0, len(t)
    while i < n:
        c = t[i]
        if c == "\\":
            i += 2
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return n


def _skip_value(t, i):
    """Index just after the PDF value that starts at t[i]."""
    n = len(t)
    while i < n and t[i] in _WS:
        i += 1
    if i >= n:
        return n
    c = t[i]
    if t.startswith("<<", i) or c == "[":
        depth = 0
        while i < n:
            if t.startswith("<<", i):
                depth += 1
                i += 2
            elif t.startswith(">>", i):
                depth -= 1
                i += 2
                if depth <= 0:
                    return i
            elif t[i] == "[":
                depth += 1
                i += 1
            elif t[i] == "]":
                depth -= 1
                i += 1
                if depth <= 0 and c == "[":
                    return i
            elif t[i] == "(":
                i = _skip_string(t, i)
            elif t[i] == "<":
                j = t.find(">", i)
                i = n if j < 0 else j + 1
            else:
                i += 1
        return n
    if c == "(":
        return _skip_string(t, i)
    if c == "<":
        j = t.find(">", i)
        return n if j < 0 else j + 1
    if c == "/":
        return _NAME_RE.match(t, i).end()
    m = re.compile(r"\d+\s+\d+\s+R(?![A-Za-z0-9])").match(t, i)
    if m:
        return m.end()
    m = re.compile(r"[^\s/<>\[\]()%]+").match(t, i)
    return m.end() if m else i + 1


def _dict_items(t):
    """{'Key': 'value text'} for the top level of the first dictionary in t."""
    out, i, n = {}, t.find("<<"), len(t)
    if i < 0:
        return out
    i += 2
    while i < n:
        while i < n and t[i] in _WS:
            i += 1
        if i >= n or t.startswith(">>", i):
            break
        if t[i] != "/":
            i += 1
            continue
        m = _NAME_RE.match(t, i)
        key, i = m.group(0)[1:], m.end()
        j = _skip_value(t, i)
        if j <= i:
            j = i + 1
        out[key] = t[i:j].strip()
        i = j
    return out


def _scan_objects(raw):
    objs, pos = {}, 0
    hdr = re.compile(rb"(?<![0-9])(\d{1,10})\s+(\d{1,5})\s+obj\b")
    while True:
        m = hdr.search(raw, pos)
        if not m:
            break
        num, start = int(m.group(1)), m.end()
        e = raw.find(b"endobj", start)
        st = raw.find(b"stream", start)
        if st != -1 and (e == -1 or st < e) and raw[start:st].rstrip().endswith(b">>"):
            dtxt = raw[start:st].decode("latin-1")
            ds = st + 6
            if raw[ds:ds + 2] == b"\r\n":
                ds += 2
            elif raw[ds:ds + 1] in (b"\n", b"\r"):
                ds += 1
            ln = _dict_items(dtxt).get("Length", "")
            de = -1
            if ln.isdigit():
                cand = ds + int(ln)
                if raw[cand:cand + 20].lstrip().startswith(b"endstream"):
                    de = cand
            if de < 0:
                de = raw.find(b"endstream", ds)
                if de < 0:
                    pos = start
                    continue
                if raw[de - 2:de] == b"\r\n":
                    de -= 2
                elif raw[de - 1:de] in (b"\n", b"\r"):
                    de -= 1
            objs[num] = (dtxt, raw[ds:de])
            pos = raw.find(b"endstream", de) + 9 if raw.find(b"endstream", de) >= 0 else de
        elif e != -1:
            nx = hdr.search(raw, start)
            if nx and nx.start() < e:                       # this object has no "endobj": stop at the next one
                objs[num] = (raw[start:nx.start()].decode("latin-1"), None)
                pos = nx.start()
            else:
                objs[num] = (raw[start:e].decode("latin-1"), None)
                pos = e + 6
        else:
            pos = start
    extra = {}
    for num, (d, data) in list(objs.items()):       # objects stored inside compressed object streams
        if data is None or not re.search(r"/Type\s*/ObjStm", d):
            continue
        it = _dict_items(d)
        try:
            if "DecodeParms" in it or ("Filter" in it and "FlateDecode" not in it["Filter"]):
                continue
            dec = zlib.decompress(data) if "Filter" in it else data
            cnt, first = int(it["N"]), int(it["First"])
            nums = [int(x) for x in re.findall(rb"\d+", dec[:first])]
            for k in range(cnt):
                onum, off = nums[2 * k], nums[2 * k + 1]
                end = nums[2 * k + 3] if k + 1 < cnt else len(dec) - first
                extra.setdefault(onum, (dec[first + off:first + end].decode("latin-1"), None))
        except Exception:
            continue
    for k, v in extra.items():
        objs.setdefault(k, v)
    return objs


def _resolve(objs, val):
    m = re.fullmatch(r"(\d+)\s+\d+\s+R", (val or "").strip())
    if m and int(m.group(1)) in objs:
        return objs[int(m.group(1))][0].strip()
    return (val or "").strip()


def _first_leaf(objs, num, inh, depth=0):
    if depth > 40 or num not in objs:
        return None
    items = _dict_items(objs[num][0])
    inh = dict(inh)
    for k in ("Resources", "MediaBox", "CropBox", "Rotate"):
        if k in items:
            inh[k] = items[k]
    if "Kids" in items or re.search(r"/Type\s*/Pages", objs[num][0]):
        kids = _resolve(objs, items.get("Kids"))
        for r in _REF_RE.findall(kids):
            res = _first_leaf(objs, int(r), inh, depth + 1)
            if res:
                return res
        return None
    return num, items, inh


def _extract_first_page(path):
    """(bytes of a one-page PDF, width/height of that page) or None when the file cannot be handled."""
    if os.path.getsize(path) > 400 * 1024 * 1024:
        return None
    with open(path, "rb") as f:
        raw = f.read()
    if re.search(rb"/Encrypt\s*(<<|\d+\s+\d+\s+R)", raw):
        return None
    objs = _scan_objects(raw)
    roots = re.findall(rb"/Root\s+(\d+)\s+\d+\s+R", raw)
    root = int(roots[-1]) if roots else None
    if root not in objs:
        root = next((k for k, v in objs.items() if re.search(r"/Type\s*/Catalog", v[0])), None)
    if root is None:
        return None
    pages_ref = _REF_RE.match(_dict_items(objs[root][0]).get("Pages", ""))
    if not pages_ref:
        return None
    leaf = _first_leaf(objs, int(pages_ref.group(1)), {})
    if not leaf:
        return None
    _num, items, inh = leaf
    page = {k: v for k, v in items.items() if k not in
            ("Parent", "Annots", "B", "AA", "StructParents", "Thumb", "PieceInfo", "Metadata", "Type", "LastModified")}
    for k, v in inh.items():
        page.setdefault(k, v)
    if "MediaBox" not in page:
        page["MediaBox"] = "[0 0 612 792]"
    keep, stack, total = {}, [], 0
    for v in page.values():
        stack += [int(x) for x in _REF_RE.findall(v)]
    while stack:
        n = stack.pop()
        if n in keep or n not in objs:
            continue
        keep[n] = objs[n]
        total += len(objs[n][0]) + (len(objs[n][1]) if objs[n][1] else 0)
        if len(keep) > 30000 or total > 96 * 1024 * 1024:
            return None
        stack += [int(x) for x in _REF_RE.findall(objs[n][0])]
    top = max(list(keep) + [0])
    pages_n, page_n, cat_n = top + 1, top + 2, top + 3
    out = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
    offs = {}
    for n in sorted(keep):
        d, data = keep[n]
        offs[n] = len(out)
        if data is None:
            body = d.strip().encode("latin-1")
        else:
            if re.search(r"/Length\s+\d+(\s+\d+\s+R(?![A-Za-z0-9]))?", d):
                d2 = re.sub(r"/Length\s+\d+(\s+\d+\s+R(?![A-Za-z0-9]))?", "/Length %d" % len(data), d, count=1)
            else:
                d2 = d.replace("<<", "<< /Length %d" % len(data), 1)
            body = d2.strip().encode("latin-1") + b"\nstream\n" + data + b"\nendstream"
        out += b"%d 0 obj\n" % n + body + b"\nendobj\n"
    pd = "<< /Type /Page /Parent %d 0 R %s >>" % (pages_n, " ".join("/%s %s" % (k, v) for k, v in page.items()))
    for n, txt in ((pages_n, "<< /Type /Pages /Kids [%d 0 R] /Count 1 >>" % page_n), (page_n, pd),
                   (cat_n, "<< /Type /Catalog /Pages %d 0 R >>" % pages_n)):
        offs[n] = len(out)
        out += b"%d 0 obj\n" % n + txt.encode("latin-1") + b"\nendobj\n"
    xpos = len(out)
    out += b"xref\n0 %d\n" % (cat_n + 1)
    for n in range(cat_n + 1):
        out += (b"%010d 00000 n \n" % offs[n]) if n in offs else b"0000000000 65535 f \n"
    out += b"trailer\n<< /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (cat_n + 1, cat_n, xpos)
    aspect = 0.72
    try:
        box = [float(x) for x in re.findall(r"-?\d+\.?\d*", _resolve(objs, page.get("CropBox") or page["MediaBox"]))[:4]]
        w, h = abs(box[2] - box[0]), abs(box[3] - box[1])
        rot = int(float(re.findall(r"-?\d+\.?\d*", _resolve(objs, page.get("Rotate", "0")))[0])) % 360
        if rot in (90, 270):
            w, h = h, w
        if w > 0 and h > 0:
            aspect = w / h
    except Exception:
        pass
    return bytes(out), aspect


_FIRST_CACHE = {}


def first_page_pdf(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = (path, st.st_mtime_ns, st.st_size)
    if key not in _FIRST_CACHE:
        try:
            res = _extract_first_page(path)
        except Exception:
            res = None
        if len(_FIRST_CACHE) > 30:
            _FIRST_CACHE.clear()
        _FIRST_CACHE[key] = res
    return _FIRST_CACHE[key]


def pdf_pages(path):
    """Number of pages of a PDF (None if it cannot be worked out). Uses pypdf if it happens to be installed,
    otherwise reads the page tree directly, including compressed object streams. Results are cached."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = (path, st.st_mtime_ns, st.st_size)
    if key in _PAGES_CACHE:
        return _PAGES_CACHE[key]
    n = None
    try:
        try:
            from pypdf import PdfReader
            n = len(PdfReader(path).pages)
        except Exception:
            n = None
        if not n and st.st_size <= 400 * 1024 * 1024:
            with open(path, "rb") as f:
                raw = f.read()
            texts = [raw.decode("latin-1")]
            for m in re.finditer(rb"stream\r?\n", raw):          # compressed object streams (PDF 1.5+)
                end = raw.find(b"endstream", m.end())
                if end < 0:
                    continue
                try:
                    texts.append(zlib.decompress(raw[m.end():end]).decode("latin-1"))
                except Exception:
                    pass
            best = None
            for t in texts:
                for m in re.finditer(r"/Type\s*/Pages\b", t):
                    w = t[max(0, m.start() - 400): m.end() + 600]
                    cs = [int(c) for c in re.findall(r"/Count\s+(\d+)", w)]
                    if cs and "/Parent" not in w:
                        best = max(best or 0, max(cs))
            if best is None:
                cnt = len(re.findall(r"/Type\s*/Page\b(?!s)", texts[0]))
                best = cnt or None
            n = best
    except Exception:
        n = None
    if len(_PAGES_CACHE) > 500:
        _PAGES_CACHE.clear()
    _PAGES_CACHE[key] = n
    return n


def book_info(book_id):
    with LOCK:
        d = load()
    b = d["books"].get(book_id)
    if not b:
        return None, None
    p = best_path(b)
    orig = b.get("origName") or os.path.basename(b.get("path", "")) or (b["name"] + ".pdf")
    info = {"ok": True, "name": b["name"], "fileName": orig, "exists": p is not None,
            "usingCopy": p is not None and not os.path.isfile(b.get("path", "")),
            "size": os.path.getsize(p) if p else 0, "pages": pdf_pages(p) if p else None}
    fp = first_page_pdf(p) if p else None
    info["single"] = bool(fp)
    info["aspect"] = fp[1] if fp else 0.72
    return info, p


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            self._send(200, PAGE, "text/html; charset=utf-8")
        elif self.path == "/api/state":
            with LOCK:
                self._send(200, json.dumps(public_state(load())))
        elif self.path.startswith(("/api/info", "/api/pdf")):
            self._preview()
        else:
            self._send(404, "{}")

    def _preview(self):
        """Hover preview: /api/info (name, pages, size) and /api/pdf (the file itself, for the cover page)."""
        host = (self.headers.get("Host") or "").split(":")[0]
        if host not in ("127.0.0.1", "localhost"):            # blocks DNS-rebinding tricks
            self._send(403, "{}")
            return
        u = urllib.parse.urlparse(self.path)
        bid = (urllib.parse.parse_qs(u.query).get("id") or [""])[0]
        info, p = book_info(bid)
        if info is None:
            self._send(404, json.dumps({"ok": False}))
            return
        if u.path == "/api/info":
            self._send(200, json.dumps(info))
            return
        if not p:
            self._send(404, "{}")
            return
        if (urllib.parse.parse_qs(u.query).get("first") or [""])[0] == "1":
            fp = first_page_pdf(p)
            if fp:
                self._send(200, fp[0], "application/pdf")
                return
        try:
            size = os.path.getsize(p)
            start, end, code = 0, size - 1, 200
            m = re.match(r"bytes=(\d*)-(\d*)$", self.headers.get("Range") or "")
            if m and (m.group(1) or m.group(2)):
                if m.group(1):
                    start = int(m.group(1))
                    end = int(m.group(2)) if m.group(2) else size - 1
                else:
                    start = max(0, size - int(m.group(2)))
                end = min(end, size - 1)
                if start > end:
                    self.send_response(416)
                    self.send_header("Content-Range", "bytes */%d" % size)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                code = 206
            self.send_response(code)
            self.send_header("Content-Type", "application/pdf")
            self.send_header("Content-Length", str(end - start + 1))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Disposition", "inline")
            self.send_header("Cache-Control", "no-store")
            if code == 206:
                self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
            self.end_headers()
            with open(p, "rb") as f:
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = f.read(min(1 << 20, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except OSError:
            pass

    def _upload(self):
        """A PDF dropped onto the page: the browser sends its bytes, we keep a copy in the library folder."""
        name = os.path.basename(urllib.parse.unquote(self.headers.get("X-Filename", "")))
        n = int(self.headers.get("Content-Length") or 0)
        os.makedirs(COPY_DIR, exist_ok=True)
        tmp = os.path.join(COPY_DIR, "upload_" + uuid.uuid4().hex + ".part")
        left = n
        with open(tmp, "wb") as f:
            while left > 0:
                chunk = self.rfile.read(min(1 << 20, left))
                if not chunk:
                    break
                f.write(chunk)
                left -= len(chunk)
        try:
            if left > 0 or n <= 0 or not name.lower().endswith(".pdf"):
                os.remove(tmp)
                with LOCK:
                    st = public_state(load())
                self._send(200, json.dumps({"ok": False, "error": "Only complete PDF files can be added.", "state": st}))
                return
            with LOCK:
                d = load()
                if any(book_signature(b) == (nfc(name).lower(), n) for b in d["books"].values()):
                    os.remove(tmp)
                    self._send(200, json.dumps({"ok": True, "duplicate": True, "state": public_state(d)}))
                    return
                s, b = choose_slot(d, os.path.splitext(name)[0], self.headers.get("X-Slot"), self.headers.get("X-Shelf"))
                final = os.path.join(COPY_DIR, uuid.uuid4().hex[:8] + "_" + safe_name(name))
                os.replace(tmp, final)
                d["books"]["%d-%d" % (s, b)] = {"name": os.path.splitext(name)[0], "path": final, "copy": final,
                                               "origName": name, "size": n}
                save(d)
                self._send(200, json.dumps({"ok": True, "duplicate": False, "name": os.path.splitext(name)[0],
                                            "shelf": s, "state": public_state(d)}))
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass

    def do_POST(self):
        # Only accept requests coming from our own page.
        origin = self.headers.get("Origin")
        host = self.headers.get("Host", "")
        if origin and origin not in ("http://" + host,):
            self._send(403, json.dumps({"ok": False, "error": "Forbidden"}))
            return
        try:
            if self.path == "/api/upload":
                self._upload()
                return
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}")
            action = self.path.rsplit("/", 1)[-1]
            if action not in ("add", "open", "reveal", "rename", "delete", "shelf", "tag", "removeshelf", "move", "importfolder", "syncimport"):
                self._send(404, "{}")
                return
            ok, err, st = handle(action, body)
            self._send(200, json.dumps({"ok": ok, "error": err, "state": st}))
        except Exception as e:
            with LOCK:
                st = public_state(load())
            self._send(200, json.dumps({"ok": False, "error": "Error: %s" % e, "state": st}))


def migrate_copies():
    """Books added by older versions: make a safety copy while the original still exists."""
    with LOCK:
        d = load()
        changed = False
        for b in d["books"].values():
            if not b.get("copy") and os.path.isfile(b.get("path", "")):
                try:
                    b["copy"] = make_copy(b["path"])
                    changed = True
                except Exception:
                    pass
        if changed:
            save(d)


def main():
    try:
        migrate_copies()
    except Exception:
        pass
    try:
        server = ThreadingHTTPServer(("127.0.0.1", 8765), Handler)
    except OSError:
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    url = "http://127.0.0.1:%d/" % port
    print("My PDF Library is running at", url)
    print("Keep this window open while you use the library. Close it to quit.")
    if not os.environ.get("LIB_NO_BROWSER"):
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    try:
        for stream in (sys.stdout, sys.stderr):      # never crash on a name the console cannot show
            try:
                stream.reconfigure(errors="replace")
            except Exception:
                pass
        print("Python", sys.version.split()[0], "on", {"darwin": "macOS", "win32": "Windows"}.get(sys.platform, sys.platform))
        if not chooser_available():
            print("WARNING: no file chooser is available, so the 'choose a PDF' window cannot open.")
            if IS_WIN:
                print("Reinstall Python from python.org and keep 'tcl/tk and IDLE' ticked.")
            elif IS_MAC:
                print("The Mac chooser (osascript) was not found. Install Python from python.org.")
            else:
                print("Install tkinter, for example:  sudo apt install python3-tk")
        main()
    except Exception:
        import traceback
        traceback.print_exc()
        input("\nSomething went wrong. Copy the message above and send it to Claude.\nPress Enter to close...")
