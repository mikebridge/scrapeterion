import json
import re
import unicodedata
from collections import Counter, defaultdict
from urllib.parse import urlencode

import scrapy
from scrapy import signals
from scrapy.exceptions import DontCloseSpider

# The catalogue is only served from /api/, which robots.txt disallows,
# so those requests opt out of RobotsTxtMiddleware explicitly.
API_META = {'dont_obey_robotstxt': True}
PAGE_LIMIT = 200
# The site chooses the catalogue from the requester's location: www serves
# the US list from a US address (e.g. GitHub Actions) but redirects to ca.
# from a Canadian one.
HOSTS = {
    'US': 'https://www.criterionchannel.com',
    'CA': 'https://ca.criterionchannel.com',
}
SITE_URL = 'https://www.criterionchannel.com'
JW_MEDIA_URL = 'https://cdn.jwplayer.com/v2/media/{}'
JW_IMG_URL = 'https://cdn.jwplayer.com/v2/media/{}/images/default_16x9.webp'


def slugify(text: str) -> str:
    # mirrors the slug function used by criterionchannel.com
    text = text.lower().strip().replace('+', '-plus-').replace('&', '-and-')
    text = unicodedata.normalize('NFKD', text)
    text = re.sub(r'[̀-ͯ]', '', text)
    text = re.sub(r'[^a-z0-9]+', '-', text)
    return text.strip('-')


def join_names(names: list) -> str:
    if len(names) < 3:
        return ' and '.join(names)
    return f"{', '.join(names[:-1])}, and {names[-1]}"


def parse_json_list(value) -> list:
    if isinstance(value, list):
        return value
    try:
        result = json.loads(value or '[]')
    except ValueError:
        return []
    return result if isinstance(result, list) else []


class FilmsByGenreSpider(scrapy.Spider):
    name = 'films_by_genre'
    allowed_domains = ['criterionchannel.com', 'cdn.jwplayer.com']
    custom_settings = {
        'AUTOTHROTTLE_ENABLED': True,
        'CONCURRENT_REQUESTS_PER_DOMAIN': 4,
    }

    def __init__(self, geo='US', **kwargs):
        super().__init__(**kwargs)
        self.geo = 'CA' if geo.upper() == 'CA' else 'US'
        self.host = HOSTS[self.geo]
        self.films = {}
        self.genres = defaultdict(list)
        self.countries = defaultdict(set)
        self.details = {}
        self.phase = 'listing'

    @classmethod
    def from_crawler(cls, crawler, *args, **kwargs):
        spider = super().from_crawler(crawler, *args, **kwargs)
        crawler.signals.connect(spider.on_idle, signal=signals.spider_idle)
        return spider

    def start_requests(self):
        yield scrapy.Request(f'{self.host}/api/all-films/filters', meta=API_META,
                             callback=self.parse_filters)

    def results_request(self, filter_key=None, filter_value=None, pagination_key=None):
        params = {'page_limit': PAGE_LIMIT}
        if filter_key:
            params[filter_key] = filter_value
        if pagination_key:
            params['pagination_key'] = pagination_key
        return scrapy.Request(
            f'{self.host}/api/all-films/results?{urlencode(params)}',
            callback=self.parse_results,
            meta={**API_META, 'filter_key': filter_key, 'filter_value': filter_value})

    def parse_filters(self, response):
        groups = {g['value']: g['options'] for g in response.json()['filterGroups']}
        self.country_names = {o['value']: o['label'] for o in groups['countries']}
        yield self.results_request()
        for option in groups['genres']:
            yield self.results_request('genres', option['value'])
        for option in groups['countries']:
            yield self.results_request('countries', option['value'])

    def parse_results(self, response):
        data = response.json()
        filter_key = response.meta['filter_key']
        filter_value = response.meta['filter_value']
        for item in data['items']:
            if item.get('contentType') != 'film':
                continue
            media_id = item['mediaid']
            if filter_key == 'genres':
                self.genres[media_id].append(filter_value)
            elif filter_key == 'countries':
                self.countries[media_id].add(self.country_names[filter_value])
            else:
                self.films[media_id] = item

        next_key = (data.get('paging') or {}).get('next_pagination_key')
        if next_key and data['items']:
            yield self.results_request(filter_key, filter_value, next_key)

    def on_idle(self):
        # listing pages done -> fetch per-film details -> emit everything
        if self.phase == 'listing':
            self.phase = 'media'
            self.logger.info('Fetching details for %d films', len(self.films))
            for media_id in self.films:
                self.crawler.engine.crawl(scrapy.Request(
                    JW_MEDIA_URL.format(media_id), callback=self.parse_media,
                    cb_kwargs={'media_id': media_id}))
        elif self.phase == 'media':
            self.phase = 'emit'
            self.crawler.engine.crawl(scrapy.Request(
                'data:,', callback=self.emit_films, dont_filter=True))
        else:
            return
        raise DontCloseSpider

    def parse_media(self, response, media_id):
        playlist = response.json().get('playlist') or [{}]
        self.details[media_id] = playlist[0]

    def emit_films(self, response):
        country_codes = self.build_country_code_map()
        for media_id, film in self.films.items():
            details = self.details.get(media_id, {})
            title = film['title']
            slug = slugify(title)
            yield {
                'title': title,
                'url': f'{SITE_URL}/films/{media_id}/{slug}',
                'img': JW_IMG_URL.format(media_id),
                'country': self.primary_country(media_id, details, country_codes),
                'year': (film.get('release_date') or '')[:4],
                'director': join_names(parse_json_list(details.get('director'))),
                'slug': slug,
                'genre': self.genres.get(media_id, []),
                'geo': self.geo,
            }

    def build_country_code_map(self) -> dict:
        # JW Player lists ISO codes (primary first); the site's filters use
        # display names. Learn code -> name from single-country films.
        votes = defaultdict(Counter)
        for media_id, names in self.countries.items():
            codes = parse_json_list(self.details.get(media_id, {}).get('country'))
            if len(codes) == 1 and len(names) == 1:
                votes[codes[0]][next(iter(names))] += 1
        return {code: counter.most_common(1)[0][0] for code, counter in votes.items()}

    def primary_country(self, media_id, details, country_codes) -> str:
        names = self.countries.get(media_id, set())
        if len(names) == 1:
            return next(iter(names))
        codes = parse_json_list(details.get('country'))
        if codes and country_codes.get(codes[0]) in names:
            return country_codes[codes[0]]
        return sorted(names)[0] if names else 'Unknown'
