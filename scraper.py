import os
import re
import yaml
import requests
from lxml import etree
from feedgen.feed import FeedGenerator
from datetime import datetime, timezone


SOURCE_NS = {
    'rss': 'http://purl.org/rss/1.0/',
    'content': 'http://purl.org/rss/1.0/modules/content/',
    'dc': 'http://purl.org/dc/elements/1.1/',
    'atom': 'http://www.w3.org/2005/Atom',
    'media': 'http://search.yahoo.com/mrss/',
}


def load_config():
    with open('config.yaml', 'r', encoding='utf-8') as f:
        return yaml.safe_load(f)


def fetch_rss(url: str, user_agent: str, timeout: int = 30) -> bytes:
    """Récupère le flux RSS source via requests."""
    headers = {
        "User-Agent": user_agent,
        "Accept": "application/rss+xml, application/xml, text/xml, */*",
    }
    resp = requests.get(url, headers=headers, timeout=timeout)
    resp.raise_for_status()
    return resp.content


def parse_date(date_str: str):
    """Parse une date RSS (RFC 822) vers un datetime UTC."""
    if not date_str:
        return datetime.now(timezone.utc)
    try:
        from email.utils import parsedate_to_datetime
        dt = parsedate_to_datetime(date_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return datetime.now(timezone.utc)


def extract_entries(xml_bytes: bytes):
    """Extrait les items du flux RSS source."""
    # On nettoie les namespaces pour simplifier les requêtes XPath
    parser = etree.XMLParser(recover=True, huge_tree=True)
    root = etree.fromstring(xml_bytes, parser=parser)

    articles = []
    # Les <item> sont dans le namespace RSS 1.0 (source Tribuna)
    items = root.xpath('//item') or root.xpath('//rss:item', namespaces=SOURCE_NS)

    for item in items:
        def get_text(tag, default=""):
            nodes = item.xpath(f'./{tag}/text()')
            if not nodes:
                nodes = item.xpath(f'./{tag}')
                if nodes and hasattr(nodes[0], 'text') and nodes[0].text:
                    return " ".join(nodes[0].text.split()).strip()
                return default
            return " ".join(" ".join(nodes).split()).strip()

        title = get_text('title')
        link = get_text('link') or get_text('guid')
        description = get_text('description')
        pub_date_raw = get_text('pubDate')

        if not title or not link:
            continue

        # Cherche une image : enclosure, media:content, ou <img> dans description
        image = ""
        enclosures = item.xpath('.//enclosure/@url')
        if enclosures:
            image = enclosures[0]
        else:
            media = item.xpath('.//media:content/@url', namespaces=SOURCE_NS)
            if media:
                image = media[0]
            else:
                m = re.search(r'<img[^>]+src=["\']([^"\']+)["\']', description or "")
                if m:
                    image = m.group(1)

        # Catégories (tags)
        categories = item.xpath('.//category/text()')
        categories = [c.strip() for c in categories if c.strip()]

        articles.append({
            'title': title,
            'url': link,
            'description': description,
            'image': image,
            'pub_date': parse_date(pub_date_raw),
            'categories': categories,
        })

    return articles


def generate_rss(articles, config):
    fg = FeedGenerator()
    fg.title(config['site']['rss_title'])
    fg.link(href=config['site']['source_rss'], rel='alternate')
    fg.link(href=os.environ.get('RSS_URL', 'https://buzzplus225.github.io/tribunau/feed.xml'), rel='self')
    fg.description(config['site']['rss_description'])
    fg.language('fr')
    fg.lastBuildDate(datetime.now(timezone.utc))

    for article in articles:
        fe = fg.add_entry()
        fe.title(article['title'])
        fe.link(href=article['url'])
        fe.pubDate(article['pub_date'])
        fe.guid(article['url'], permalink=True)

        content = article['description'] or ''
        if article['image'] and article['image'] not in content:
            content = f'<p><img src="{article["image"]}" alt="" style="max-width:100%;" /></p>' + content

        fe.description(content)
        fe.content(content, type='html')

        for cat in article['categories']:
            fe.category(term=cat)

    fg.rss_file('feed.xml')
    print(f"✅ Flux RSS généré avec {len(articles)} articles")


if __name__ == "__main__":
    config = load_config()
    source_url = config['site']['source_rss']
    ua = config['options'].get('user_agent', 'Mozilla/5.0')

    print(f"🌐 Récupération du flux source : {source_url}")
    try:
        xml_bytes = fetch_rss(source_url, ua)
    except Exception as e:
        print(f"❌ Erreur lors du téléchargement : {e}")
        raise SystemExit(1)

    print(f"📄 Flux reçu ({len(xml_bytes)} octets)")

    articles = extract_entries(xml_bytes)[:config['options']['max_items']]
    print(f"🔎 {len(articles)} articles extraits")

    if not articles:
        print("❌ Aucun article récupéré — feed.xml ne sera pas écrasé.")
        raise SystemExit(1)

    generate_rss(articles, config)
