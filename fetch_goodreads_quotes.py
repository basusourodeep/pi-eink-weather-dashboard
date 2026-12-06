"""One-off: pull popular quotes from Goodreads into goodreads_quotes.json ([quote, author, book]).
Re-run by hand when you want a fresh mix; the dashboard only reads the JSON.
"""
import html
import json
import os
import re
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "goodreads_quotes.json")
MAX_CHARS = 160  # longer quotes don't fit the dashboard's quote box
MAX_CREDIT = 53  # author + book; longest that fits the credit line (the classic list's longest)
PAGES = [("quotes", 15)] + [(f"quotes/tag/{t}", 3) for t in
         ("wisdom", "life", "philosophy", "books", "inspirational", "humor", "writing", "happiness")]
SKIP_TAGS = ("misattributed", "attributed-no-source")


def text(s):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", s)).split())


def parse(page):
    out = []
    for block in page.split('class="quoteText"')[1:]:
        body, _, rest = block.partition('class="quoteFooter"')
        footer = rest.split("class='action'")[0]
        if any(t in footer for t in SKIP_TAGS):
            continue
        m = re.match(r">\s*(.*?)&#8213;", body, re.S)  # up to the dash before the author; quotes can span <br>s
        spans = re.findall(r'class="authorOrTitle"[^>]*>(.*?)</(?:span|a)>', body, re.S)
        if not m or not spans:
            continue
        quote = text(m.group(1)).removeprefix("“").removesuffix("”").strip()  # only Goodreads' own wrapper
        author = text(spans[0]).rstrip(",").strip()
        book = text(spans[1]).split(":")[0].strip() if len(spans) > 1 else ""
        if len(author) + len(book) > MAX_CREDIT:
            book = ""
        if quote and len(quote) <= MAX_CHARS and quote.count('"') % 2 == 0:  # odd = mangled dialogue
            out.append([quote, author, book])
    return out


def fetch(path, page):
    req = urllib.request.Request(f"https://www.goodreads.com/{path}?page={page}",
                                 headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64)"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read().decode("utf-8", "replace")


def main():
    quotes, seen = [], set()
    for path, n in PAGES:
        for p in range(1, n + 1):
            try:
                got = parse(fetch(path, p))
            except Exception as exc:
                print(f"{path} p{p} failed: {exc}", file=sys.stderr)
                continue
            for q in got:
                key = re.sub(r"\W", "", q[0].lower())
                if key not in seen:
                    seen.add(key)
                    quotes.append(q)
            print(f"{path} p{p}: +{len(got)} (total {len(quotes)})")
            time.sleep(1.5)  # be polite
    if len(quotes) < 50:  # don't overwrite a good file with a broken scrape
        sys.exit(f"only {len(quotes)} quotes, keeping old {OUT}")
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(quotes, fh, ensure_ascii=False, indent=0)
    print("wrote", len(quotes), "to", OUT)


if __name__ == "__main__":
    sample = ('<div class="quoteText">\n &ldquo;Be yourself.&rdquo; <br /> &#8213; '
              '<span class="authorOrTitle"> Oscar Wilde, </span> <span id="x"><a class="authorOrTitle" '
              'href="/work/1">Lady Windermere</a></span></div><div class="quoteFooter"> tags </div>')
    assert parse(sample) == [["Be yourself.", "Oscar Wilde", "Lady Windermere"]], parse(sample)
    poem = sample.replace("Be yourself.", "Line one<br>line two.")
    assert parse(poem)[0][0] == "Line one line two.", parse(poem)
    long = sample.replace("Lady Windermere", "A Very Long Essay Title: With a Subtitle That Goes On and On")
    assert parse(long)[0][2] == "A Very Long Essay Title", parse(long)
    main()
