import os
import re
import yaml
from lxml import html
from feedgen.feed import FeedGenerator
from datetime import datetime, timedelta, timezone
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeout


def load_config():
    with open('config.yaml', 'r', encoding='utf-8') as f:
        return yaml.safe_load(f)


def extract_text(element, xpath_expr, default=""):
    results = element.xpath(xpath_expr)
    if results:
        if hasattr(results[0], 'text_content'):
            text = results[0].text_content()
        else:
            text = str(results[0])
        return " ".join(text.split()).strip()
    return default


def extract_attribute(element, xpath_expr, attr, base_url="", default=""):
    results = element.xpath(xpath_expr)
    if results:
        value = results[0].strip() if hasattr(results[0], 'strip') else str(results[0]).strip()
        if attr == "href" and not value.startswith(("http://", "https://")):
            if base_url:
                value = base_url + value if value.startswith('/') else base_url + '/' + value
        return value
    return default


def parse_relative_time(time_str):
    time_str = time_str.strip()
    now = datetime.now(timezone.utc)

    if "Aujourd" in time_str:
        match = re.search(r'(\d{1,2}):(\d{2})', time_str)
        if match:
            hour, minute = int(match.group(1)), int(match.group(2))
            return now.replace(hour=hour, minute=minute, second=0, microsecond=0)

    if "Hier" in time_str:
        match = re.search(r'(\d{1,2}):(\d{2})', time_str)
        if match:
            hour, minute = int(match.group(1)), int(match.group(2))
            yesterday = now - timedelta(days=1)
            return yesterday.replace(hour=hour, minute=minute, second=0, microsecond=0)

    patterns = [
        (r'il y a (\d+) minute', 'minutes'),
        (r'il y a (\d+) heure', 'hours'),
        (r'il y a (\d+) jour', 'days'),
        (r'il y a (\d+) semaine', 'weeks'),
    ]
    for pattern, unit in patterns:
        match = re.search(pattern, time_str, re.IGNORECASE)
        if match:
            value = int(match.group(1))
            if unit == 'minutes': return now - timedelta(minutes=value)
            elif unit == 'hours': return now - timedelta(hours=value)
            elif unit == 'days': return now - timedelta(days=value)
            elif unit == 'weeks': return now - timedelta(weeks=value)

    return now


def fetch_html(url: str, user_agent: str, timeout_ms: int = 60000) -> str:
    """Récupère le HTML via un vrai navigateur Chromium (contourne le WAF)."""
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-gpu",
            ],
        )
        context = browser.new_context(
            user_agent=user_agent,
            locale="fr-FR",
            timezone_id="Europe/Paris",
            viewport={"width": 1366, "height": 900},
            java_script_enabled=True,
        )
        # Masque le flag navigator.webdriver (détection headless)
        context.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
        )
        page = context.new_page()

        try:
            page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            # Attend que les cartes d'articles soient présentes (max 15s, non bloquant)
            try:
                page.wait_for_selector("article, div.post, div.card, div[class*='blog-item']", timeout=15000)
            except PlaywrightTimeout:
                print("⚠️ Timeout sur l'attente des cartes — on continue avec le DOM actuel.")
            # Laisse le temps au lazy-loading (images) de se déclencher
            page.wait_for_timeout(2000)
            html_content = page.content()
        finally:
            browser.close()

    return html_content


def scrape_articles(config):
    url = config['site']['url']
    base_url = config['options'].get('base_url', '')
    ua = config['options'].get('user_agent', 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                                                  'AppleWebKit/537.36 (KHTML, like Gecko) '
                                                  'Chrome/124.0.0.0 Safari/537.36')

    print(f"🌐 Chargement de {url} via Chromium...")
    try:
        html_content = fetch_html(url, ua)
    except PlaywrightTimeout as e:
        print(f"❌ Timeout Playwright: {e}")
        raise
    except Exception as e:
        print(f"❌ Erreur Playwright: {e}")
        raise

    print(f"📄 HTML reçu ({len(html_content)} caractères)")

    tree = html.fromstring(html_content)
    posts = tree.xpath(config['xpath']['post_container'])
    print(f"🔎 {len(posts)} conteneurs candidats trouvés")

    articles = []
    for post in posts[:config['options']['max_items']]:
        try:
            article = {
                'title': extract_text(post, config['xpath']['title']),
                'url': extract_attribute(post, config['xpath']['url'], 'href', base_url=base_url),
                'image': extract_attribute(post, config['xpath']['image'], 'src', base_url=base_url),
                'description': extract_text(post, config['xpath']['description']),
                'pub_time': extract_text(post, config['xpath']['pub_time']),
                'views': extract_text(post, config['xpath']['views'], '0'),
                'comments': extract_text(post, config['xpath']['comments'], '0'),
            }

            if article['title'] and article['url']:
                if config['options']['time_relative'] and article['pub_time']:
                    article['pub_date'] = parse_relative_time(article['pub_time'])
                else:
                    article['pub_date'] = datetime.now(timezone.utc)
                articles.append(article)
                print(f"  ✓ {article['title'][:70]}")
        except Exception as e:
            print(f"⚠️ Erreur sur un article: {e}")
            continue

    print(f"✅ {len(articles)} articles retenus")
    return articles


def generate_rss(articles, config):
    fg = FeedGenerator()
    fg.title(config['site']['rss_title'])
    fg.link(href=config['site']['url'], rel='alternate')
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

        content = f"<p>{article['description']}</p>"
        if article['image']:
            content += f'<p><img src="{article["image"]}" alt="{article["title"]}" style="max-width:100%;" /></p>'
        content += f"<p><small>👁️ {article['views']} vues | 💬 {article['comments']} commentaires</small></p>"
        content += f'<p><a href="{article["url"]}">Lire l\'article complet →</a></p>'

        fe.description(content)
        fe.content(content, type='html')

    fg.rss_file('feed.xml')
    print(f"✅ Flux RSS généré avec {len(articles)} articles")


if __name__ == "__main__":
    config = load_config()
    articles = scrape_articles(config)
    if not articles:
        print("❌ Aucun article récupéré — le flux ne sera pas régénéré pour éviter d'écraser feed.xml par du vide.")
        raise SystemExit(1)
    generate_rss(articles, config)
