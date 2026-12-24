#!/usr/bin/env python3
"""
Apple Documentation Discovery Crawler
Discovers documentation pages through Apple's JSON API.

For each root in framework_roots.json, the pages come from Apple's navigator
index (one request per root). Roots without an index are crawled by following
links from page to page.
"""

import asyncio
import aiohttp
import copy
import json
import sys
from pathlib import Path
from typing import Set, Dict, List
from tqdm import tqdm
import argparse

from common import (RateLimiter, fetch, page_url, data_root, canonical_path, doc_path_from_link,
                    extract_references, root_of, matches_frameworks)
import update_roots
from update_roots import load_roots, save_roots, add_root, refresh_from_catalog


def navigator_pages(index: dict) -> Dict[str, dict]:
    """{page path: node} for every page a navigator index lists, in all languages"""
    pages = {}
    stack = [node for tree in index['interfaceLanguages'].values() for node in tree]
    while stack:
        node = stack.pop()
        stack.extend(node.get('children', []))
        path = doc_path_from_link(node.get('path', ''))
        if path:
            pages.setdefault(path, node)
    return pages


class DocumentationCrawler:
    """Crawls Apple's documentation API to discover all pages"""

    def __init__(self, output_dir: Path, frameworks: List[str] = None, rate: float = 5.0,
                 roots_file: Path = None, refresh_catalog: bool = False):
        self.output_dir = Path(output_dir)
        self.requested = [canonical_path(f) for f in frameworks] if frameworks else None  # None = all
        self.refresh_catalog = refresh_catalog

        # Root list
        self.roots_file = roots_file
        self.roots = load_roots(roots_file)
        self._saved_roots = copy.deepcopy(self.roots)
        self.new_roots: List[str] = []
        self.indexed_roots: Set[str] = set()  # Roots listed from a navigator index

        # State tracking
        self.discovered_urls: Set[str] = set()
        self.processed_urls: Set[str] = set()
        self.url_metadata: Dict[str, dict] = {}
        self.unknown_frameworks: List[str] = []
        self.failed: Dict[str, str] = {}  # URL -> reason, for pages that could not be fetched

        # Progress tracking
        self.pbar = None

        # Rate limiting
        self.rate_limiter = RateLimiter(requests_per_second=rate)

    def save_state(self):
        """Save current discovery state"""
        state_file = self.output_dir / 'discovery_state.json'
        state = {
            'discovered_urls': list(self.discovered_urls),
            'processed_urls': list(self.processed_urls),
            'url_metadata': self.url_metadata,
        }
        with open(state_file, 'w') as f:
            json.dump(state, f, indent=2)

    def load_state(self):
        """Load previous discovery state for resume"""
        state_file = self.output_dir / 'discovery_state.json'
        if state_file.exists():
            with open(state_file, 'r') as f:
                state = json.load(f)
            self.discovered_urls = set(state['discovered_urls'])
            self.processed_urls = set(state['processed_urls'])
            self.url_metadata = state['url_metadata']
            print(f"Resumed: {len(self.processed_urls)} processed, {len(self.discovered_urls) - len(self.processed_urls)} remaining")

    def normalize_identifier(self, identifier: str) -> str:
        """Normalize an Apple doc identifier or link to a page path"""
        return doc_path_from_link(identifier)

    def note_root(self, name: str):
        """List a root met in a link if the root list doesn't have it yet"""
        if add_root(self.roots, name):
            self.new_roots.append(name)

    def save_roots_if_changed(self):
        if self.roots != self._saved_roots:
            save_roots(self.roots, self.roots_file)
            self._saved_roots = copy.deepcopy(self.roots)

    async def update_roots(self, session: aiohttp.ClientSession):
        """Add the roots in Apple's technology catalog"""
        added, error = await refresh_from_catalog(session, self.rate_limiter, self.roots)
        if error:
            print(f"\nWarning: could not update the root list from Apple's catalog: {error}")
            self.failed[page_url('technologies')] = error
        elif added:
            print(f"Roots added from Apple's catalog: {len(added)}")
            self.new_roots.extend(added)

    def select_roots(self) -> List[str]:
        """Every listed root, or the ones that --frameworks names"""
        names = sorted(self.roots['roots'])
        self.unknown_frameworks = []
        if self.requested is None:
            return names

        selected = []
        for request in self.requested:
            # 'design' and 'tutorials' stand for every root under them
            matches = [name for name in names if matches_frameworks(name, [request])]
            if not matches:
                self.unknown_frameworks.append(request)
            selected.extend(name for name in matches if name not in selected)
        return selected

    async def read_navigator_index(self, session: aiohttp.ClientSession, framework: str) -> bool:
        """List a framework's pages from Apple's navigator index.

        Returns False if there is no usable index, so the framework has to be
        crawled page by page instead.
        """
        url = f"{data_root()}/index/{framework.replace('/', '--')}"
        response = await fetch(session, url, self.rate_limiter)
        if 400 <= response.status < 500 and response.status != 429:
            return False
        if response.status != 200:
            # Don't answer a failing server with thousands of page requests
            reason = f"HTTP {response.status}" if response.status else response.text
            print(f"\nError fetching {url}: {reason}")
            self.failed[url] = reason
            return True

        try:
            pages = navigator_pages(json.loads(response.text))
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            print(f"\nUnreadable navigator index, crawling instead: {url} ({e!r})")
            return False

        # An index can cover more than one framework
        inside = {}
        for path, node in pages.items():
            if matches_frameworks(path, [framework]):
                inside[path] = node
            else:
                self.note_root(root_of(path))
        if not set(inside) - {framework}:
            return False

        inside.setdefault(framework, {})
        for path, node in inside.items():
            self.discovered_urls.add(path)
            self.processed_urls.add(path)
            self.url_metadata[path] = {
                'url': page_url(path),
                'title': node.get('title', ''),
                'role': node.get('type', ''),
            }
        self.indexed_roots.add(framework)
        print(f"  {len(inside)} pages listed in the navigator index")
        return True

    async def fetch_json(self, session: aiohttp.ClientSession, url: str) -> dict:
        """Fetch JSON data from URL with rate limiting and retries"""
        response = await fetch(session, url, self.rate_limiter)

        if response.status == 200:
            try:
                return json.loads(response.text)
            except ValueError as e:
                self.failed[url] = f"invalid JSON: {e}"
        elif response.status == 404:
            print(f"\nWarning: 404 Not Found: {url}")
        else:
            reason = f"HTTP {response.status}" if response.status else response.text
            print(f"\nError fetching {url}: {reason}")
            self.failed[url] = reason
        return None

    async def crawl_page(self, session: aiohttp.ClientSession, doc_path: str) -> Set[str]:
        """Crawl a single documentation page and extract references"""
        if doc_path in self.processed_urls:
            return set()

        url = page_url(doc_path)

        data = await self.fetch_json(session, url)
        if not data:
            self.processed_urls.add(doc_path)
            return set()

        # Store metadata
        self.url_metadata[doc_path] = {
            'url': url,
            'title': data.get('metadata', {}).get('title', ''),
            'role': data.get('metadata', {}).get('role', ''),
        }

        # Extract new references
        references = extract_references(data)

        # Mark as processed
        self.processed_urls.add(doc_path)

        # Update progress
        if self.pbar:
            self.pbar.update(1)

        return references

    async def crawl_framework(self, session: aiohttp.ClientSession, framework: str):
        """Discover all documentation for a single framework"""
        print(f"\nDiscovering {framework}...")
        if await self.read_navigator_index(session, framework):
            return

        # No index: start at the framework root and follow links
        self.discovered_urls.add(framework)

        while True:
            # Find this framework's unprocessed URLs
            to_process = [p for p in self.discovered_urls - self.processed_urls
                          if matches_frameworks(p, [framework])]

            if not to_process:
                break

            # Create progress bar
            if self.pbar:
                self.pbar.close()
            self.pbar = tqdm(total=len(to_process), desc=f"{framework} pages")

            # Process pages in batches
            batch_size = 10

            for i in range(0, len(to_process), batch_size):
                batch = to_process[i:i+batch_size]

                # Fetch batch concurrently
                tasks = [self.crawl_page(session, doc_path) for doc_path in batch]
                results = await asyncio.gather(*tasks)

                # Add new discovered URLs (only from current framework)
                for new_refs in results:
                    for ref in new_refs:
                        if matches_frameworks(ref, [framework]):
                            self.discovered_urls.add(ref)
                        else:
                            self.note_root(root_of(ref))

                # Save state periodically
                if i % 50 == 0:
                    self.save_state()

            if self.pbar:
                self.pbar.close()

        # Don't list a root that has no page at all
        if framework not in self.url_metadata and page_url(framework) not in self.failed:
            self.discovered_urls.discard(framework)

        # Final save
        self.save_state()

    async def crawl_all(self):
        """Discover all selected frameworks"""
        async with aiohttp.ClientSession() as session:
            if self.requested is None and self.refresh_catalog:
                await self.update_roots(session)
            queue = self.select_roots()
            if self.unknown_frameworks and self.refresh_catalog:
                # A requested name may be one Apple added since the file was updated
                await self.update_roots(session)
                queue = self.select_roots()
            for framework in self.unknown_frameworks:
                print(f"Warning: Unknown framework '{framework}', skipping")

            position = 0
            while position < len(queue):
                await self.crawl_framework(session, queue[position])
                self.save_roots_if_changed()
                position += 1
                if self.requested is None:
                    # Links can lead to roots that neither the file nor the catalog had
                    queued = set(queue)
                    queue += [name for name in self.new_roots if name not in queued]

        self.save_roots_if_changed()

        # Save final index
        self.save_index()

    def save_index(self):
        """Save complete discovered index"""
        index_file = self.output_dir / 'index.json'

        # Organize by framework
        index = {
            'frameworks': {},
            'indexed_roots': sorted(self.indexed_roots),
            'total_pages': len(self.discovered_urls),
            'processed_pages': len(self.processed_urls),
            'metadata': self.url_metadata,
        }

        # Group URLs by framework
        for url in self.discovered_urls:
            framework = root_of(url)
            if framework not in index['frameworks']:
                index['frameworks'][framework] = []
            index['frameworks'][framework].append(url)

        with open(index_file, 'w') as f:
            json.dump(index, f, indent=2)

        print(f"\nIndex saved to {index_file}")
        print(f"Total pages discovered: {len(self.discovered_urls)}")
        print(f"Total processed: {len(self.processed_urls)}")

        # Print framework breakdown
        print("\nFramework breakdown:")
        for framework, urls in sorted(index['frameworks'].items()):
            print(f"  {framework}: {len(urls)} pages")


async def main():
    parser = argparse.ArgumentParser(description='Discover Apple documentation pages')
    parser.add_argument('--frameworks', nargs='+', help='Framework roots to discover (default: all of them)')
    parser.add_argument('--roots-file', help='Root list (default: scripts/framework_roots.json)')
    parser.add_argument('--no-update-roots', action='store_true',
                        help="Don't add new technologies from Apple's catalog to the root list")
    parser.add_argument('--output', default='.', help='Output directory (default: project directory)')
    parser.add_argument('--resume', action='store_true', help='Resume from previous state')
    parser.add_argument('--rate', type=float, default=5.0, help='Maximum requests per second (default: 5)')

    args = parser.parse_args()

    output_dir = Path(__file__).parent.parent / args.output if args.output == '.' else Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)

    crawler = DocumentationCrawler(
        output_dir=output_dir,
        frameworks=args.frameworks,
        rate=args.rate,
        roots_file=args.roots_file,
        refresh_catalog=not args.no_update_roots,
    )

    if args.resume:
        crawler.load_state()

    await crawler.crawl_all()

    roots_file = args.roots_file or update_roots.ROOTS_FILE
    if crawler.new_roots:
        note = '' if args.frameworks is None else ' (only the requested frameworks were discovered)'
        print(f"\nRoots added to {roots_file}: {len(crawler.new_roots)}{note}")

    if crawler.unknown_frameworks:
        print(f"\nERROR: Unknown frameworks: {', '.join(crawler.unknown_frameworks)}")
        print(f"See {roots_file} for the available names")
        return 1

    if crawler.failed:
        print(f"\nWARNING: {len(crawler.failed)} pages could not be fetched, so some documentation may be missing:")
        for url, reason in list(crawler.failed.items())[:10]:
            print(f"  {url}  ({reason})")
        print("Run discovery again to retry.")
        return 1

    print("\nDiscovery complete!")
    return 0


if __name__ == '__main__':
    sys.exit(asyncio.run(main()))
