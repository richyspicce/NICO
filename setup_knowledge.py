"""Download offline data banks for NICO, then check that she can read them.

    python setup_knowledge.py --list         show everything available
    python setup_knowledge.py mini           Wikipedia: opening of every article
    python setup_knowledge.py nopic          Wikipedia: full articles, no pictures
    python setup_knowledge.py dictionary     Wiktionary: word meanings
    python setup_knowledge.py books          Wikibooks: free textbooks
    python setup_knowledge.py math physics chemistry biology   school Q&A
    python setup_knowledge.py school         dictionary + books + the four above
    python setup_knowledge.py starter        mini + dictionary + books + travel

Safe to stop and run again: downloads resume. Files go in D:\\NICO\\knowledge
and NICO uses every one she finds there. Delete a file to remove that bank.
"""

import argparse
import re
import shutil
import subprocess
import sys
import time

import requests

from config import KNOWLEDGE_DIR

ROOT = "https://download.kiwix.org/zim/"
HEADERS = {"User-Agent": "NICO-Assistant/1.0 (personal desktop assistant)"}


def stack(site):
    prefix = site if "." in site else f"{site}.stackexchange.com"
    return ("stack_exchange/", [f"{prefix}_en_all"])


# name -> (folder on the server, file name prefixes to try, best first)
BANKS = {
    "mini": ("wikipedia/", ["wikipedia_en_all_mini"]),
    "nopic": ("wikipedia/", ["wikipedia_en_all_nopic"]),
    "maxi": ("wikipedia/", ["wikipedia_en_all_maxi"]),
    "top": ("wikipedia/", ["wikipedia_en_top_nopic", "wikipedia_en_top_mini"]),
    "dictionary": ("wiktionary/", ["wiktionary_en_all_nopic", "wiktionary_en_all_mini", "wiktionary_en_all_maxi"]),
    "books": ("wikibooks/", ["wikibooks_en_all_nopic", "wikibooks_en_all_mini", "wikibooks_en_all_maxi"]),
    "travel": ("wikivoyage/", ["wikivoyage_en_all_nopic", "wikivoyage_en_all_mini", "wikivoyage_en_all_maxi"]),
    "quotes": ("wikiquote/", ["wikiquote_en_all_nopic", "wikiquote_en_all_mini", "wikiquote_en_all_maxi"]),
    "university": ("wikiversity/", ["wikiversity_en_all_nopic", "wikiversity_en_all_mini", "wikiversity_en_all_maxi"]),
    "math": stack("math"),
    "physics": stack("physics"),
    "chemistry": stack("chemistry"),
    "biology": stack("biology"),
    "english": stack("english"),
    "history": stack("history"),
    "electronics": stack("electronics"),
    "cs": stack("cs"),
    "stackoverflow": stack("stackoverflow.com"),
    "superuser": stack("superuser.com"),
    "askubuntu": stack("askubuntu.com"),
}
BUNDLES = {
    "school": ["dictionary", "books", "math", "physics", "chemistry", "biology"],
    "starter": ["mini", "dictionary", "books", "travel"],
}
DESCRIPTIONS = {
    "mini": "Wikipedia, opening of every article (smallest)",
    "nopic": "Wikipedia, full articles without pictures (large)",
    "maxi": "Wikipedia, everything with pictures (huge)",
    "top": "Wikipedia, the most popular articles in full",
    "dictionary": "Wiktionary word meanings", "books": "Wikibooks free textbooks",
    "travel": "Wikivoyage travel guides", "quotes": "Wikiquote famous quotes",
    "university": "Wikiversity lessons", "math": "Math Q&A (Stack Exchange)",
    "physics": "Physics Q&A", "chemistry": "Chemistry Q&A", "biology": "Biology Q&A",
    "english": "English language Q&A", "history": "History Q&A",
    "electronics": "Electronics Q&A", "cs": "Computer science Q&A",
    "stackoverflow": "Programming Q&A (very large)", "superuser": "Computer help Q&A",
    "askubuntu": "Ubuntu Q&A",
}


def gb(size):
    return f"{size / 1024 ** 3:.2f} GB"


def ensure_libzim():
    try:
        import libzim  # noqa: F401
        return
    except ImportError:
        print("Installing the library NICO uses to read these files (libzim)...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "libzim"])


def find_file(folder, prefixes):
    """Newest file on the server for the first prefix that exists."""
    page = requests.get(ROOT + folder, headers=HEADERS, timeout=60).text
    for prefix in prefixes:
        found = re.findall(rf'href="({re.escape(prefix)}_(\d{{4}}-\d{{2}})\.zim)"', page)
        if found:
            return max(found, key=lambda item: item[1])[0]
    return None


def download(url, destination, total):
    part = destination.with_suffix(".zim.part")
    attempts = 0
    while True:
        have = part.stat().st_size if part.exists() else 0
        if total and have >= total:
            break
        try:
            headers = dict(HEADERS)
            if have:
                headers["Range"] = f"bytes={have}-"
            with requests.get(url, headers=headers, stream=True, timeout=(15, 60)) as r:
                r.raise_for_status()
                if have and r.status_code != 206:
                    have = 0  # server ignored the resume request: start over
                with part.open("ab" if have else "wb") as out:
                    last = 0.0
                    for chunk in r.iter_content(chunk_size=1024 * 1024):
                        out.write(chunk)
                        have += len(chunk)
                        if time.time() - last > 2:
                            last = time.time()
                            pct = f"{have * 100 / total:.1f}%" if total else ""
                            print(f"\r  {gb(have)} {pct}      ", end="", flush=True)
            break
        except requests.RequestException as error:
            attempts += 1
            if attempts > 30:
                raise SystemExit(f"\nToo many failures ({error}). Run me again to resume.")
            print(f"\n  connection problem, retrying ({attempts})...")
            time.sleep(min(5 * attempts, 60))
    print()
    part.rename(destination)


def get_bank(name, assume_yes):
    folder, prefixes = BANKS[name]
    print(f"\n--- {name}: {DESCRIPTIONS.get(name, '')}")
    try:
        file_name = find_file(folder, prefixes)
    except requests.RequestException as error:
        print(f"  Couldn't reach the server ({error}). Skipping.")
        return False
    if not file_name:
        print(
            f"  I couldn't find this one on {ROOT}{folder}\n"
            f"  Open that page in a browser, download a file starting with "
            f"'{prefixes[0]}' and put it in {KNOWLEDGE_DIR}"
        )
        return False

    destination = KNOWLEDGE_DIR / file_name
    if destination.exists():
        print(f"  You already have {file_name}.")
        return True

    url = ROOT + folder + file_name
    head = requests.head(url, headers=HEADERS, allow_redirects=True, timeout=30)
    total = int(head.headers.get("Content-Length", 0))
    free = shutil.disk_usage(KNOWLEDGE_DIR).free
    print(f"  File: {file_name}\n  Size: {gb(total)}   Free space on this drive: {gb(free)}")
    if total and total > free - 2 * 1024 ** 3:
        print("  Not enough free space for this one. Skipping.")
        return False
    if not assume_yes and input("  Download it? (y/n) ").strip().lower() not in ("y", "yes"):
        print("  Skipped.")
        return False
    download(url, destination, total)
    return True


def main():
    parser = argparse.ArgumentParser(description="Download offline data banks for NICO.")
    parser.add_argument("banks", nargs="*", help="names to download (see --list)")
    parser.add_argument("--yes", action="store_true", help="don't ask before each download")
    parser.add_argument("--list", action="store_true", help="show what is available")
    args = parser.parse_args()

    if args.list or not args.banks:
        print(__doc__)
        print("Names:")
        for name in BANKS:
            print(f"  {name:<14}{DESCRIPTIONS.get(name, '')}")
        print("Bundles: " + ", ".join(f"{k} ({' + '.join(v)})" for k, v in BUNDLES.items()))
        return

    names = []
    for item in args.banks:
        names.extend(BUNDLES.get(item, [item]))
    unknown = [n for n in names if n not in BANKS]
    if unknown:
        raise SystemExit(f"Unknown: {', '.join(unknown)}. Run with --list to see the names.")

    ensure_libzim()
    KNOWLEDGE_DIR.mkdir(parents=True, exist_ok=True)
    for name in dict.fromkeys(names):
        get_bank(name, args.yes)

    print("\nChecking that NICO can read what you have...")
    import knowledge_base

    knowledge_base.reload_zims()
    knowledge_base.index_folder()
    for key, value in knowledge_base.status().items():
        if isinstance(value, list):
            print(f"  {key}:")
            for line in value:
                print(f"    - {line}")
        else:
            print(f"  {key}: {value}")
    started = time.perf_counter()
    reply = knowledge_base.answer("who was albert einstein")
    took = (time.perf_counter() - started) * 1000
    print(f"\nTest question took {took:.0f} ms:\n  {reply or '(no Wikipedia file yet)'}")


if __name__ == "__main__":
    main()
