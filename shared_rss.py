"""Shared validated RSS feed pool for System Breakers pipelines."""
from __future__ import annotations
import re
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET

RSS_FEEDS = ['https://apnews.com/apf-finance/feed', 'https://arstechnica.com/feed/', 'https://due.com/feed/', 'https://feeds.arstechnica.com/arstechnica/index', 'https://feeds.bbci.co.uk/news/business/rss.xml', 'https://feeds.bbci.co.uk/news/technology/rss.xml', 'https://feeds.bbci.co.uk/news/world/rss.xml', 'https://feeds.bbci.co.uk/news/world/us_and_canada/rss.xml', 'https://feeds.content.dowjones.io/public/rss/mw_marketpulse', 'https://feeds.feedburner.com/TechCrunch/', 'https://feeds.feedburner.com/TheHackersNews', 'https://feeds.feedburner.com/Zerohedge', 'https://feeds.washingtonpost.com/rss/world', 'https://finance.yahoo.com/news/rssindex', 'https://fortune.com/feed/', 'https://grahamcluley.com/feed/', 'https://hip2save.com/feed/', 'https://krebsonsecurity.com/feed/', 'https://lifehacker.com/rss', 'https://money.com/feed/', 'https://news.ycombinator.com/rss', 'https://rss.nytimes.com/services/xml/rss/nyt/Technology.xml', 'https://rss.nytimes.com/services/xml/rss/nyt/World.xml', 'https://techcrunch.com/feed/', 'https://thecyberexpress.com/feed/', 'https://thekrazycouponlady.com/feed/', 'https://thenextweb.com/feed', 'https://therecord.media/feed', 'https://venturebeat.com/feed/', 'https://wallethacks.com/feed/', 'https://www.404media.co/rss/', 'https://www.aarp.org/money/scams-fraud/info-2019/feed/', 'https://www.bankrate.com/feed/', 'https://www.bleepingcomputer.com/feed/', 'https://www.bradsdeals.com/feed', 'https://www.businessinsider.com/personal-finance/rss', 'https://www.casino.org/blog/feed/', 'https://www.cnbc.com/id/10000664/device/rss/rss.html', 'https://www.cnbc.com/id/10001147/device/rss/rss.html', 'https://www.cnet.com/rss/news/', 'https://www.consumer.ftc.gov/blog/feed', 'https://www.creditcards.com/feed/', 'https://www.darkreading.com/rss.xml', 'https://www.engadget.com/rss.xml', 'https://www.fool.com/feed/', 'https://www.forbes.com/money/feed/', 'https://www.gamblingnews.com/feed/', 'https://www.getrichslowly.org/feed/', 'https://www.gizmodo.com.au/rss', 'https://www.independent.co.uk/news/business/rss', 'https://www.infosecurity-magazine.com/rss/news/', 'https://www.kiplinger.com/feed/', 'https://www.marketwatch.com/rss/topstories', 'https://www.moneycrashers.com/feed/', 'https://www.moneyhack.com/feed/', 'https://www.moneysavingexpert.com/latest-news/feed/', 'https://www.moneyunder30.com/feed', 'https://www.nerdwallet.com/blog/feed/', 'https://www.reddit.com/r/CreditCards/.rss', 'https://www.reddit.com/r/Frugal/.rss', 'https://www.reddit.com/r/UnethicalLifeProTips/.rss', 'https://www.reddit.com/r/beermoney/.rss', 'https://www.reddit.com/r/churning/.rss', 'https://www.reddit.com/r/lifehacks/.rss', 'https://www.reddit.com/r/personalfinance/.rss', 'https://www.scamwatch.gov.au/feed/', 'https://www.schneier.com/feed/', 'https://www.schneier.com/feed/atom/', 'https://www.techmeme.com/feed.xml', 'https://www.technologyreview.com/feed/', 'https://www.technologyreview.com/topics/artificial-intelligence/feed/', 'https://www.techradar.com/rss', 'https://www.theguardian.com/money/rss', 'https://www.theguardian.com/technology/rss', 'https://www.theguardian.com/world/rss', 'https://www.thelotter.com/blog/feed/', 'https://www.thepennyhoarder.com/feed/', 'https://www.theregister.com/headlines.rss', 'https://www.theverge.com/ai-artificial-intelligence/rss/index.xml', 'https://www.theverge.com/rss/index.xml', 'https://www.wired.com/feed/rss', 'https://www.wired.com/feed/tag/ai/latest/rss', 'https://www.wired.com/feed/tag/cybersecurity/latest/rss', 'https://www.wisebread.com/feed/', 'https://www.zdnet.com/topic/artificial-intelligence/rss.xml']

def fetch_validated_feed(url: str, timeout: int = 15) -> list[dict]:
    req=Request(url,headers={"User-Agent":"SystemBreakers/1.0 RSS validator"})
    try:
        raw=urlopen(req,timeout=timeout).read(2_000_000)
        root=ET.fromstring(raw)
    except Exception:
        return []
    out=[]
    for item in root.findall('.//item'):
        title=(item.findtext('title') or '').strip()
        link=(item.findtext('link') or '').strip()
        desc=re.sub(r'<[^>]+>',' ',item.findtext('description') or '')
        desc=re.sub(r'\s+',' ',desc).strip()
        if title and link and link.startswith(('http://','https://')):
            out.append({"title":title,"link":link,"description":desc,"feed":url})
    return out

def poll_validated_feeds(feeds=None, per_feed=30):
    rows=[]
    for url in (feeds or RSS_FEEDS):
        rows.extend(fetch_validated_feed(url)[:per_feed])
    seen=set(); result=[]
    for row in rows:
        key=row["link"]
        if key not in seen:
            seen.add(key); result.append(row)
    return result
