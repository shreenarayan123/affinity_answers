import argparse
import json
import re
import time
from urllib.parse import urljoin, quote_plus

import pandas as pd
from playwright.sync_api import sync_playwright

OLX_BASE = "https://www.olx.in"
DEFAULT_URL = "https://www.olx.in/items/q-car-cover"

def build_search_url_from_query(q: str) -> str:
    return f"{OLX_BASE}/items/q-{quote_plus(q)}"

def gentle_scroll(page, max_cycles=20, pause=0.8, min_delta=3000):
    """
    Scrolls down the page gradually. Stops early if the page height
    doesn't grow by at least `min_delta` px between cycles.
    """
    last_height = 0
    for i in range(max_cycles):
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        time.sleep(pause)
        height = page.evaluate("document.body.scrollHeight")
        if height - last_height < min_delta:
            break
        last_height = height

def extract_text_safe(locator):
    try:
        txt = locator.inner_text().strip()
        return re.sub(r"\s+", " ", txt)
    except Exception:
        return ""

def try_get_price(card):
    """
    OLX keeps changing selectors; try a few reasonable patterns.
    """
    candidates = [
        "span[data-aut-id='itemPrice']",
        "span:has-text('₹')",
        "p:has-text('₹')",
        "span:near(:text('₹'), 0)",  # not always supported
        "span",
    ]
    for sel in candidates:
        try:
            el = card.locator(sel).first
            if el and el.count() > 0:
                txt = extract_text_safe(el)
                if "₹" in txt or re.search(r"\d", txt):
                    return txt
        except Exception:
            pass
    return ""

def try_get_location(card):
    candidates = [
        "[data-aut-id='item-location']",
        "span:has-text(',')",  # many locations look like "City, State"
        "span",
        "p",
    ]
    for sel in candidates:
        try:
            el = card.locator(sel).first
            if el and el.count() > 0:
                txt = extract_text_safe(el)
                # Heuristic: shortish, includes comma or district/city-like words
                if 3 <= len(txt) <= 80 and ("," in txt or "Nagar" in txt or "City" in txt):
                    return txt
        except Exception:
            pass
    return ""

def main():
    parser = argparse.ArgumentParser(description="Scrape OLX search results to CSV/JSON.")
    parser.add_argument("--url", type=str, default=DEFAULT_URL,
                        help="Full OLX search URL (e.g., https://www.olx.in/items/q-car-cover)")
    parser.add_argument("--query", type=str, default=None,
                        help="If provided, builds an OLX search URL from this query (e.g., 'car cover').")
    parser.add_argument("--out_csv", type=str, default="olx_results.csv")
    parser.add_argument("--out_json", type=str, default="olx_results.json")
    parser.add_argument("--max_scrolls", type=int, default=20,
                        help="Max scroll cycles to load more results.")
    args = parser.parse_args()

    target_url = build_search_url_from_query(args.query) if args.query else args.url

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            locale="en-IN",
            geolocation={"latitude": 28.6139, "longitude": 77.2090},  # Delhi-ish
            permissions=[]
        )
        page = context.new_page()
        page.set_default_timeout(15000)

        print(f"Navigating to: {target_url}")
        page.goto(target_url, wait_until="domcontentloaded")
        try:
            page.click("button:has-text('Accept')", timeout=3000)
        except Exception:
            pass
        gentle_scroll(page, max_cycles=args.max_scrolls)

        # Grab all apparent listing anchors
        # OLX often uses /item/ or /ad/ in item links
        anchors = page.locator("a[href*='/item/'], a[href*='/ad/']")
        count = anchors.count()
        print(f"Found {count} candidate links")

        seen = set()
        rows = []

        for i in range(count):
            a = anchors.nth(i)
            try:
                href = a.get_attribute("href") or ""
            except Exception:
                href = ""
            if not href:
                continue

            # Normalize absolute URL & dedupe
            url_abs = urljoin(OLX_BASE, href)
            if url_abs in seen:
                continue
            seen.add(url_abs)

            title = extract_text_safe(a)
            card = a.locator("xpath=ancestor::article | ancestor::div | ancestor::li").first

            price = try_get_price(card) if card else ""
            location = try_get_location(card) if card else ""

            rows.append({
                "title": title,
                "price": price,
                "location": location,
                "url": url_abs
            })

        
        df = pd.DataFrame(rows)
        if not df.empty:
            df.drop_duplicates(subset=["url"], inplace=True)
           
            for col in ["title", "price", "location"]:
                df[col] = df[col].astype(str).str.strip()
        else:
            print("No results parsed. The page structure may have changed or content is geo/AB-test gated.")

        # Save
        df.to_csv(args.out_csv, index=False, encoding="utf-8-sig")
        with open(args.out_json, "w", encoding="utf-8") as f:
            json.dump(df.to_dict(orient="records"), f, ensure_ascii=False, indent=2)

        print(f"Saved {len(df)} results to {args.out_csv} and {args.out_json}")

        context.close()
        browser.close()

if __name__ == "__main__":
    main()
