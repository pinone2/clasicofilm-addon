import html
import json
import os
import re
import urllib.parse
import urllib.request

BLOG_FEED_URL = "https://www.classicofilm.com/feeds/posts/default"
OUTPUT_DIR = "addon"


def fetch_json(url):
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (ClasicoFilm-Stremio-Builder/1.2)"}
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8"))


def get_all_posts():
    posts = []
    start_index = 1
    max_results = 150

    while True:
        url = (
            f"{BLOG_FEED_URL}?alt=json"
            f"&start-index={start_index}&max-results={max_results}"
        )
        data = fetch_json(url)
        entries = data.get("feed", {}).get("entry", [])
        if not entries:
            break
        posts.extend(entries)
        if len(entries) < max_results:
            break
        start_index += max_results

    return posts


def strip_styles_and_scripts(raw_html):
    text = html.unescape(raw_html)
    text = re.sub(r"<style\b[^>]*>.*?</style>", " ", text, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"<script\b[^>]*>.*?</script>", " ", text, flags=re.IGNORECASE | re.DOTALL)
    return text


def extract_hf_mp4_urls(raw_html):
    text = strip_styles_and_scripts(raw_html)
    text = urllib.parse.unquote(text)

    pattern = r"https?://huggingface\.co/[^\s'\"<>\\]+\.mp4(?:\?[^\s'\"<>\\]*)?"
    matches = re.findall(pattern, text, flags=re.IGNORECASE)

    cleaned = []
    for u in matches:
        u = u.replace("/blob/", "/resolve/")
        if u not in cleaned:
            cleaned.append(u)
    return cleaned


def extract_resolution(title_text):
    match = re.search(
        r"\b(UHD-?\s*2160p|UHD-?\s*1080p|4K|FHD|HD-?\s*1080p|HD-?\s*720p|1080p|720p|2160p)\b",
        title_text,
        flags=re.IGNORECASE
    )
    return match.group(1).replace(" ", "").upper() if match else "MP4"


def extract_year(title_text, body_text):
    m_title = re.search(r"\((\d{4})\)", title_text)
    if m_title:
        return int(m_title.group(1))
    m_body = re.search(r"\bA[ñn]o\s+(\d{4})\b", body_text)
    if m_body:
        return int(m_body.group(1))
    return None


def clean_movie_title(title_text):
    t = re.sub(
        r"\b(UHD-?\s*2160p|UHD-?\s*1080p|4K|FHD|HD-?\s*1080p|HD-?\s*720p|1080p|720p|2160p)\b",
        "",
        title_text,
        flags=re.IGNORECASE
    )
    t = re.sub(r"\(\d{4}\)", "", t)
    t = re.sub(r"\s+", " ", t).strip(" -–—|/·:")
    return t


def extract_poster(entry, raw_html):
    clean_html = strip_styles_and_scripts(raw_html)
    img_matches = re.findall(r"<img[^>]+src=['\"]([^'\"]+)['\"]", clean_html, flags=re.IGNORECASE)
    for src in img_matches:
        src_clean = html.unescape(src)
        if any(skip in src_clean.lower() for skip in ["resources.blogblog.com", "img1.blogblog.com", "spacer.gif", "icon"]):
            continue
        return src_clean

    thumb = entry.get("media$thumbnail", {})
    if isinstance(thumb, dict) and thumb.get("url"):
        return thumb["url"]
    return None


def extract_synopsis(plain_body):
    match = re.search(
        r"\bSinopsis\b\s*[:\-–—]?\s*(.+?)(?=\b(?:Premios|Cr[ií]ticas?|Reparto|Direcci[oó]n|Guion|M[uú]sica|Fotograf[ií]a|Productora|G[eé]nero|Ficha\s+t[eé]cnica|Ver\s+online|Descargar)\b|$)",
        plain_body,
        flags=re.IGNORECASE
    )
    if match:
        synopsis = re.sub(r"\s+", " ", match.group(1)).strip()
        synopsis = re.sub(r"\b(?:body|html)\s*,\s*(?:html|body)\s*\{.*$", "", synopsis, flags=re.IGNORECASE).strip()
        if len(synopsis) > 25:
            return synopsis[:600]
    return None


def find_imdb_id(clean_title, year):
    if not clean_title:
        return None
    query = urllib.parse.quote(clean_title)
    url = f"https://v3-cinemeta.strem.io/catalog/movie/top/search={query}.json"
    try:
        data = fetch_json(url)
        metas = data.get("metas", [])
        if not metas:
            return None

        if year:
            for item in metas:
                item_year = str(item.get("year", ""))
                if str(year) in item_year:
                    imdb_id = item.get("id", "")
                    if imdb_id.startswith("tt"):
                        return imdb_id

        first_id = metas[0].get("id", "")
        return first_id if first_id.startswith("tt") else None
    except Exception:
        return None


def main():
    os.makedirs(os.path.join(OUTPUT_DIR, "catalog", "movie"), exist_ok=True)
    os.makedirs(os.path.join(OUTPUT_DIR, "stream", "movie"), exist_ok=True)

    posts = get_all_posts()
    print(f"Entradas obtenidas del feed: {len(posts)}")

    metas = []
    streams_by_imdb = {}

    for entry in posts:
        raw_title = html.unescape(entry.get("title", {}).get("$t", "")).strip()
        raw_content = entry.get("content", {}).get("$t", "")
        clean_html = strip_styles_and_scripts(raw_content)
        plain_body = re.sub(r"<[^>]+>", " ", clean_html)
        plain_body = re.sub(r"\s+", " ", plain_body).strip()

        hf_urls = extract_hf_mp4_urls(raw_content)
        if not hf_urls:
            continue

        resolution = extract_resolution(raw_title)
        year = extract_year(raw_title, plain_body)
        clean_title = clean_movie_title(raw_title)
        imdb_id = find_imdb_id(clean_title, year)

        if not imdb_id:
            print(f"[AVISO] No se encontró IMDb ID para: '{raw_title}' (limpio: '{clean_title}', año: {year})")
            continue

        poster_url = extract_poster(entry, raw_content)
        synopsis = extract_synopsis(plain_body)

        if imdb_id not in streams_by_imdb:
            streams_by_imdb[imdb_id] = []
            meta_item = {
                "id": imdb_id,
                "type": "movie",
                "name": clean_title or raw_title
            }
            if year:
                meta_item["year"] = year
            if poster_url:
                meta_item["poster"] = poster_url
                meta_item["background"] = poster_url
            if synopsis:
                meta_item["description"] = synopsis
            metas.append(meta_item)

        for idx, mp4_url in enumerate(hf_urls, start=1):
            label = f"ClasicoFilm · {resolution} · MP4"
            if len(hf_urls) > 1:
                label += f" ({idx})"

            stream_obj = {
                "name": resolution,
                "title": label,
                "url": mp4_url
            }
            if stream_obj not in streams_by_imdb[imdb_id]:
                streams_by_imdb[imdb_id].append(stream_obj)

        print(f"[OK] Añadida: {clean_title} ({year}) [{resolution}] -> {imdb_id} ({len(hf_urls)} MP4)")

    with open("manifest.json", "r", encoding="utf-8") as f:
        manifest_data = json.load(f)
    with open(os.path.join(OUTPUT_DIR, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest_data, f, ensure_ascii=False, indent=2)

    for logo_name in ["logo.png", "logo.jpg", "logo.jpeg", "logo.webp"]:
        if os.path.exists(logo_name):
            with open(logo_name, "rb") as src_img, open(os.path.join(OUTPUT_DIR, logo_name), "wb") as dst_img:
                dst_img.write(src_img.read())

    catalog_path = os.path.join(OUTPUT_DIR, "catalog", "movie", "classicofilm-mp4.json")
    with open(catalog_path, "w", encoding="utf-8") as f:
        json.dump({"metas": metas}, f, ensure_ascii=False, indent=2)

    for imdb_id, stream_list in streams_by_imdb.items():
        stream_path = os.path.join(OUTPUT_DIR, "stream", "movie", f"{imdb_id}.json")
        with open(stream_path, "w", encoding="utf-8") as f:
            json.dump({"streams": stream_list}, f, ensure_ascii=False, indent=2)

    print(f"\nProceso terminado. Total películas en Stremio: {len(metas)}")


if __name__ == "__main__":
    main()
