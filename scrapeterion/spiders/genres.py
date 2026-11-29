import scrapy


class GenresSpider(scrapy.Spider):
    name = 'genres'
    allowed_domains = ['criterionchannel.com']

    def start_requests(self):
        # /api/ is disallowed by robots.txt but is the only source of the genre list
        yield scrapy.Request('https://www.criterionchannel.com/api/all-films/filters',
                             meta={'dont_obey_robotstxt': True})

    def parse(self, response, **kwargs):
        for group in response.json()['filterGroups']:
            if group['value'] == 'genres':
                for option in group['options']:
                    yield {'slug': option['value'], 'name': option['label']}
