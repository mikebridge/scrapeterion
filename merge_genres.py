#!/usr/bin/env python3

import argparse
import json
from typing import List

import json_lines
import orjson


def main(filename) -> list:
    movies: dict = {}
    with open(filename, 'rb') as f:
        for movie in json_lines.reader(f):
            movie['genre'] = as_list(movie.get('genre'))
            movie['geo'] = as_list(movie.get('geo'))
            # the url contains the site's media id, so it is stable across regions
            existing_movie = movies.get(movie['url'], None)
            if existing_movie:
                merge_with_existing(existing_movie, movie, 'genre')
                merge_with_existing(existing_movie, movie, 'geo')
            else:
                movies[movie['url']] = movie
    films = list(movies.values())
    make_slugs_unique(films)
    return films


def as_list(value) -> list:
    if not value:
        return []
    return value if isinstance(value, list) else [value]


def merge_with_existing(existing_movie, new_movie, key):
    for value in new_movie[key]:
        if value not in existing_movie[key]:
            existing_movie[key].append(value)


def make_slugs_unique(films: list):
    # different films can share a title; the app looks films up by slug
    seen = set()
    for film in sorted(films, key=lambda f: (f['year'], f['url'])):
        slug = film['slug']
        if slug in seen:
            slug = f"{film['slug']}-{film['year']}"
            n = 2
            while slug in seen:
                slug = f"{film['slug']}-{film['year']}-{n}"
                n += 1
            film['slug'] = slug
        seen.add(slug)


def as_json_lines(films: list) -> str:
    result = '[\n'
    count = len(films)
    for film in films:
        count = count - 1
        json_bytes = orjson.dumps(film)
        result = result + json_bytes.decode('utf-8')
        result = f'{result},\n' if count > 0 else f'{result}\n'

    result = result + ']'
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(
        description='Take duplicate movies and merge string genres into an array'
    )
    parser.add_argument('-f', '--file',
                        help='Path to .jl file',
                        required=True)
    args = parser.parse_args()

    if not args.file:
        parser.print_help()
        print("")
    else:
        films: List[dict] = main(args.file)
        print(as_json_lines(films))
        #json_bytes: List[bytes] = [orjson.dumps(film_dict) for film_dict in films]
        #json_bytes = orjson.dumps(films, option=orjson.OPT_APPEND_NEWLINE)
        #print(json_bytes.decode('utf-8'))
        #for film_bytes in json_bytes:
        #    print(film_bytes.decode('utf-8'))