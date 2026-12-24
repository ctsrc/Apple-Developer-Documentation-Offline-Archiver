#!/usr/bin/env python3
"""
Apple Documentation JSON Downloader
Downloads all discovered documentation pages as JSON files and creates manifest.

Apple's navigator index may leave pages out, so for frameworks listed from it,
pages that downloaded pages link to are downloaded as well. Those are recorded
in .docsync/linked.json, so that resuming doesn't lose them.
"""

import asyncio
import aiohttp
import json
import hashlib
from pathlib import Path
from typing import Dict, Set
from tqdm import tqdm
import argparse
import time
from datetime import datetime

from common import (RateLimiter, fetch, page_url, canonical_path, load_manifest_file,
                    extract_references, root_of, matches_frameworks, write_json)
from update_roots import load_roots, save_roots, add_root

SAVE_INTERVAL = 30.0  # Seconds between progress saves; the files are large for a full download


class DocumentationDownloader:
    """Downloads all documentation JSON files"""

    def __init__(self, base_dir: Path, index_file: Path, rate: float = 5.0, roots_file: Path = None):
        self.base_dir = Path(base_dir)
        self.index_file = Path(index_file)
        self.roots_file = roots_file

        # Directories
        self.raw_json_dir = self.base_dir / 'raw-json'
        self.docsync_dir = self.base_dir / '.docsync'

        # Create directories
        self.raw_json_dir.mkdir(parents=True, exist_ok=True)
        self.docsync_dir.mkdir(parents=True, exist_ok=True)

        # State
        self.manifest: Dict[str, dict] = {}
        self.downloaded: Set[str] = set()

        # Stats
        self.stats = {
            'total': 0,
            'downloaded': 0,
            'failed': 0,
            'skipped': 0,
            'linked': 0,  # Pages found through links, not listed in the index
        }

        # Following links (set up by download_all)
        self.queue: list = []
        self.known: Set[str] = set()
        self.linked: Set[str] = set()  # Pages found through links, in this run or earlier ones
        self.linked_file = self.docsync_dir / 'linked.json'
        self.follow_roots: Set[str] = set()
        self.roots: Dict = {}
        self.new_roots: list = []

        # Rate limiting
        self.rate_limiter = RateLimiter(requests_per_second=rate)

    def load_index(self) -> Dict:
        """Load the discovery index"""
        with open(self.index_file, 'r') as f:
            return json.load(f)

    def load_manifest(self):
        """Load existing manifest if it exists"""
        manifest_file = self.docsync_dir / 'manifest.json'
        if manifest_file.exists():
            self.manifest = load_manifest_file(manifest_file)
            print(f"Loaded existing manifest with {len(self.manifest)} entries")

    def save_manifest(self):
        """Save manifest to disk"""
        write_json(self.docsync_dir / 'manifest.json', self.manifest)

    def load_linked(self):
        if self.linked_file.exists():
            with open(self.linked_file, 'r') as f:
                self.linked = set(json.load(f))

    def save_progress(self):
        """Save linked pages first: a page recorded in the manifest is not read
        again, so the pages it links to must already be on record"""
        if self.linked:
            write_json(self.linked_file, sorted(self.linked))
        self.save_manifest()
        if self.new_roots:
            save_roots(self.roots, self.roots_file)

    def follow_links(self, doc_path: str, data: dict):
        """Queue pages this one links to that the navigator index didn't list"""
        if root_of(doc_path) not in self.follow_roots:
            return
        for path in sorted(extract_references(data)):
            root = root_of(path)
            if path in self.known:
                continue
            if root in self.follow_roots:
                self.known.add(path)
                self.linked.add(path)
                self.queue.append(path)
                self.stats['linked'] += 1
            elif add_root(self.roots, root):
                self.new_roots.append(root)

    def calculate_sha256(self, content: str) -> str:
        """Calculate SHA256 hash of content"""
        return hashlib.sha256(content.encode('utf-8')).hexdigest()

    async def download_page(self, session: aiohttp.ClientSession, doc_path: str) -> bool:
        """Download a single documentation page"""
        url = page_url(doc_path)
        response = await fetch(session, url, self.rate_limiter)

        if response.status != 200:
            reason = f"HTTP {response.status}" if response.status else response.text
            print(f"\nFailed ({reason}): {url}")
            self.stats['failed'] += 1
            return False

        try:
            content = response.text
            data = json.loads(content)
        except ValueError as e:
            print(f"\nInvalid JSON ({e}): {url}")
            self.stats['failed'] += 1
            return False

        try:
            # Save JSON file
            output_file = self.raw_json_dir / f'{doc_path}.json'
            output_file.parent.mkdir(parents=True, exist_ok=True)

            with open(output_file, 'w') as f:
                json.dump(data, f, indent=2)

            # Update manifest
            self.manifest[doc_path] = {
                'url': url,
                'local_path': str(output_file.relative_to(self.base_dir)),
                'last_modified': response.headers.get('Last-Modified', ''),
                'etag': response.headers.get('ETag', ''),
                'sha256': self.calculate_sha256(content),
                'downloaded_at': datetime.now().isoformat(),
                'title': data.get('metadata', {}).get('title', ''),
                'role': data.get('metadata', {}).get('role', ''),
            }
        except OSError as e:
            print(f"\nCould not save {doc_path}: {e}")
            self.stats['failed'] += 1
            return False

        self.downloaded.add(doc_path)
        self.stats['downloaded'] += 1
        self.follow_links(doc_path, data)
        return True

    async def download_all(self, frameworks: list = None):
        """Download all pages from index"""
        # Load index
        index = self.load_index()

        # Load existing manifest
        self.load_manifest()

        # Get list of pages to download
        pages_to_download = []

        # 'design' and 'tutorials' select every framework under them
        wanted = [canonical_path(f) for f in frameworks] if frameworks else None
        selected = [name for name in index['frameworks']
                    if wanted is None or matches_frameworks(name, wanted)]
        for name in selected:
            pages_to_download.extend(index['frameworks'][name])

        # Pages that an earlier run found through links
        self.load_linked()
        pages_to_download.extend(sorted(p for p in self.linked if root_of(p) in selected))

        # A page can be listed under several capitalizations. Apple's URLs are
        # case-insensitive, so keep one copy of each.
        pages_to_download = list(dict.fromkeys(canonical_path(p) for p in pages_to_download))

        # Filter out already downloaded (if resuming)
        already_downloaded = [p for p in pages_to_download if p in self.manifest]
        pages_to_download = [p for p in pages_to_download if p not in self.manifest]
        self.stats['skipped'] = len(already_downloaded)

        self.queue = pages_to_download
        self.known = set(pages_to_download) | set(self.manifest)
        self.follow_roots = set(selected) & set(index.get('indexed_roots', []))
        if self.follow_roots:
            self.roots = load_roots(self.roots_file)

        print(f"\nDownloading {len(pages_to_download)} pages...")
        if self.stats['skipped'] > 0:
            print(f"Skipping {self.stats['skipped']} already downloaded pages")

        # Download in batches
        batch_size = 10

        async with aiohttp.ClientSession() as session:
            with tqdm(total=len(pages_to_download), desc="Downloading") as pbar:
                position = 0
                last_save = time.monotonic()
                # The queue grows while links are being followed
                while position < len(pages_to_download):
                    batch = pages_to_download[position:position+batch_size]
                    position += len(batch)

                    # Download batch concurrently
                    tasks = [self.download_page(session, doc_path) for doc_path in batch]
                    await asyncio.gather(*tasks)

                    pbar.total = len(pages_to_download)
                    pbar.update(len(batch))

                    # Save progress periodically
                    if time.monotonic() - last_save >= SAVE_INTERVAL:
                        self.save_progress()
                        last_save = time.monotonic()

        # Final save
        self.save_progress()
        self.stats['total'] = len(pages_to_download)

        # Print stats
        print("\n" + "="*60)
        print("Download Statistics:")
        print(f"  Total to download: {self.stats['total']}")
        print(f"  Successfully downloaded: {self.stats['downloaded']}")
        print(f"  Failed: {self.stats['failed']}")
        print(f"  Skipped (already downloaded): {self.stats['skipped']}")
        print(f"  Total in manifest: {len(self.manifest)}")
        if self.stats['linked']:
            print(f"  Found through links (not in the navigator index): {self.stats['linked']}")
        print("="*60)

        if self.new_roots:
            print("\nAdded to the root list from links, but not covered by this discovery run:")
            print(f"  {', '.join(sorted(self.new_roots))}")
            print("Run 01_discover_docs.py and this script again to include them.")

        print(f"\nManifest saved to: {self.docsync_dir / 'manifest.json'}")

    def create_initial_version_snapshot(self):
        """Create initial version snapshot"""
        version_file = self.docsync_dir / 'versions' / f'{datetime.now().strftime("%Y-%m-%d_%H-%M")}.json'
        version_file.parent.mkdir(parents=True, exist_ok=True)

        snapshot = {
            'timestamp': datetime.now().isoformat(),
            'type': 'initial_download',
            'stats': self.stats,
            'total_pages': len(self.manifest),
            'frameworks': {},
        }

        # Count pages per framework
        for doc_path in self.manifest.keys():
            framework = doc_path.split('/')[0]
            snapshot['frameworks'][framework] = snapshot['frameworks'].get(framework, 0) + 1

        with open(version_file, 'w') as f:
            json.dump(snapshot, f, indent=2)

        print(f"Version snapshot saved to: {version_file}")


async def main():
    parser = argparse.ArgumentParser(description='Download Apple documentation JSON files')
    parser.add_argument('--frameworks', nargs='+', help='Frameworks to download (default: all)')
    parser.add_argument('--base-dir', default='.', help='Base directory (default: project directory)')
    parser.add_argument('--index', default='./index.json', help='Index file from discovery step')
    parser.add_argument('--roots-file', help='Root list (default: scripts/framework_roots.json)')
    parser.add_argument('--rate', type=float, default=5.0, help='Maximum requests per second (default: 5)')

    args = parser.parse_args()

    base_dir = Path(__file__).parent.parent / args.base_dir if args.base_dir == '.' else Path(args.base_dir)
    index_file = Path(__file__).parent.parent / args.index if args.index.startswith('./') else Path(args.index)

    if not index_file.exists():
        print(f"Error: Index file not found: {index_file}")
        print("Please run 01_discover_docs.py first to create the index")
        return

    downloader = DocumentationDownloader(base_dir=base_dir, index_file=index_file, rate=args.rate,
                                         roots_file=args.roots_file)
    await downloader.download_all(frameworks=args.frameworks)

    # Create initial version snapshot
    downloader.create_initial_version_snapshot()

    print("\nDownload complete!")
    print("\nNext steps:")
    print("  1. Run 03_json_to_markdown.py to convert JSON to Markdown")
    print("  2. Use update_check.py in the future to check for documentation updates")


if __name__ == '__main__':
    asyncio.run(main())
