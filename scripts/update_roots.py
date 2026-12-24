#!/usr/bin/env python3
"""
Framework Root List

framework_roots.json lists the documentation collections ("roots") that
discovery covers. Run this script to add the ones Apple's technology catalog has
that the file doesn't. Discovery does this too, and also adds roots it meets in
links.
"""

import asyncio
import aiohttp
import argparse
import json
import sys
from pathlib import Path

from common import RateLimiter, fetch, page_url, doc_path_from_link, root_of, write_json

ROOTS_FILE = Path(__file__).parent / 'framework_roots.json'


def load_roots(path: Path = None) -> dict:
    """{'roots': {name: {'title', 'source'}}, 'excluded': {name: reason}}"""
    with open(path or ROOTS_FILE, 'r', encoding='utf-8') as f:
        return json.load(f)


def save_roots(data: dict, path: Path = None):
    """Save the list in name order, so that changes to it are easy to review"""
    data['roots'] = dict(sorted(data['roots'].items()))
    write_json(path or ROOTS_FILE, data)


def add_root(data: dict, name: str, title: str = '', source: str = 'link') -> bool:
    """List a new root. Returns False if it is already listed or is excluded."""
    if name in data['roots'] or name in data.get('excluded', {}):
        return False
    data['roots'][name] = {'title': title, 'source': source}
    return True


def catalog_roots(catalog: dict) -> dict:
    """{root name: title} for everything Apple's technology catalog links to"""
    roots = {}
    for reference in catalog.get('references', {}).values():
        url = reference.get('url', '')
        if reference.get('type') != 'topic' or not url.startswith('/'):
            continue
        path = doc_path_from_link(url)
        if not path:
            continue
        name = root_of(path)
        # An entry can point at a page inside a framework; its title names that page
        if path == name:
            roots[name] = reference.get('title', '')
        else:
            roots.setdefault(name, '')
    return roots


async def refresh_from_catalog(session, limiter: RateLimiter, data: dict):
    """Add the roots in Apple's catalog to `data`.

    Returns (names added, None), or ([], reason) if the catalog couldn't be read.
    """
    response = await fetch(session, page_url('technologies'), limiter)
    if response.status != 200:
        return [], f'HTTP {response.status}' if response.status else response.text
    try:
        found = catalog_roots(json.loads(response.text))
    except (ValueError, AttributeError) as e:
        return [], f'unreadable catalog ({e})'
    if not found:
        return [], 'the catalog listed no technologies (has its format changed?)'

    added = []
    for name, title in sorted(found.items()):
        if add_root(data, name, title, source='catalog'):
            added.append(name)
        elif title and name in data['roots'] and not data['roots'][name].get('title'):
            data['roots'][name]['title'] = title
    return added, None


async def main():
    parser = argparse.ArgumentParser(description="Add new technologies from Apple's catalog to the root list")
    parser.add_argument('--roots-file', help='Root list to update (default: scripts/framework_roots.json)')
    args = parser.parse_args()

    data = load_roots(args.roots_file)
    async with aiohttp.ClientSession() as session:
        added, error = await refresh_from_catalog(session, RateLimiter(), data)

    if error:
        print(f"ERROR: Could not read Apple's technology catalog: {error}")
        return 1

    save_roots(data, args.roots_file)
    for name in added:
        print(f"  + {name}")
    print(f"Roots added: {len(added)} ({len(data['roots'])} listed)")
    return 0


if __name__ == '__main__':
    sys.exit(asyncio.run(main()))
