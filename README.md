# Apple Developer Documentation Offline Archive

Download and maintain a complete offline archive of Apple Developer Documentation in AI-optimized formats (Markdown + JSON), with git-like incremental updates.

## Features

- **Offline Access** - Complete documentation available without internet
- **AI-Optimized** - Clean Markdown format perfect for AI/LLM processing
- **Git-Like Updates** - Incremental updates with `check`, `pull`, and `status` commands
- **Multiple Formats** - Raw JSON + AI-friendly Markdown
- **Smart Caching** - Only downloads changed pages using ETags
- **Resume Support** - Continue interrupted downloads
- **Framework Selection** - Download only what you need

## Quick Start

```bash
# Clone or download this repository
git clone https://github.com/OxADD1/Apple-Developer-Documentation-Offline-Archive.git
cd Apple-Developer-Documentation-Offline-Archive

# Setup
python3 -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate
pip install --upgrade pip
pip install -r scripts/requirements.txt

# Download SwiftData documentation (a small framework to test with)
python scripts/01_discover_docs.py --frameworks swiftdata
python scripts/02_download_json.py --frameworks swiftdata
python scripts/03_json_to_markdown.py --frameworks swiftdata

# Later: Check for updates
python scripts/update_check.py
python scripts/update_pull.py
```

## Installation

### Prerequisites

- Python 3.9 to 3.13. Python 3.8 also works on Intel Macs (including macOS 10.15 Catalina) and x86_64 Linux. The pinned dependencies have no prebuilt packages for Python 3.14.
- Free disk space, depending on the frameworks you download
- Internet connection for downloads and updates

### Setup

1. **Create Virtual Environment**

```bash
python3 -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate
```

2. **Install Dependencies**

```bash
pip install --upgrade pip
pip install -r scripts/requirements.txt
```

If pip tries to compile a package and fails, add `--only-binary=:all:` to the install command.

3. **Optional: PDF Support** (not required for Markdown/JSON)

PDF generation needs [pandoc](https://pandoc.org/) and XeLaTeX. See [Generate PDF Documentation](#generate-pdf-documentation).

## Usage

### Initial Download

#### Step 1: Discover Documentation

Crawls Apple's API to discover all available documentation pages.

**Important:** The discovery process respects framework boundaries.
- If you run it without arguments, it will crawl all default frameworks.
- If you specify frameworks (e.g., `--frameworks swift`), it will **only** crawl those specific frameworks.
- Cross-framework references are intentionally ignored to allow selective downloads.

```bash
# Discover all default frameworks (swift, swiftui, uikit, foundation, etc.)
python scripts/01_discover_docs.py

# Discover specific frameworks only
python scripts/01_discover_docs.py --frameworks swift swiftui

# Resume interrupted discovery
python scripts/01_discover_docs.py --resume
```

**Output:** `index.json` with complete documentation hierarchy

Pages are listed once, whatever capitalization Apple uses for them. If any page can't be fetched after retries, the script lists them and exits with an error. Run it again to retry.

#### Step 2: Download JSON

Downloads all discovered pages as JSON files:

```bash
# All frameworks
python scripts/02_download_json.py

# Specific frameworks
python scripts/02_download_json.py --frameworks swift swiftui
```

**Duration:** about 1 minute per 300 pages at the default 5 requests/second. SwiftData (about 550 pages) takes a couple of minutes.

**Output:**
- `raw-json/` - Original Apple JSON
- `.docsync/manifest.json` - Metadata for update tracking

#### Step 3: Convert to Markdown

Converts JSON to clean, AI-readable Markdown:

```bash
# All frameworks
python scripts/03_json_to_markdown.py

# Specific frameworks
python scripts/03_json_to_markdown.py --frameworks swift swiftui
```

**Output:** `markdown/` - Markdown files with YAML frontmatter

SwiftData (about 550 pages) converts in a few seconds.

### Update System (Git-Like)

#### Check for Updates (`git fetch`)

```bash
python scripts/update_check.py
```

**Example output:**
```
 Updates available: 2 pages

Modified pages:
  [CHANGED] swiftui/tabview
            TabView
  [CHANGED] swift/array
            Array
```

This detects changes to pages you already have. To find new pages, run discovery, download, and conversion again.

The summary also counts pages that no longer exist on Apple's server (404) and pages it couldn't check, such as when the server sends no ETag.

#### Show Status (`git status`)

```bash
python scripts/update_status.py
```

Shows current documentation state, last update check, and available updates.

#### Pull Updates (`git pull`)

```bash
# Download all updates
python scripts/update_pull.py

# Specific framework only
python scripts/update_pull.py --frameworks swiftui

# Skip markdown conversion
python scripts/update_pull.py --no-convert
```

**Output:**
- Updated JSON and Markdown files
- Changelog in `.docsync/changelog/`
- Version snapshot

After downloading, `update_pull.py` reconverts every page in the frameworks that had changes, not only the changed pages.

## Directory Structure

```
Apple-Developer-Documentation-Offline-Archive/
├── scripts/
│   ├── 01_discover_docs.py    # Recursive documentation crawler
│   ├── 02_download_json.py    # JSON downloader with manifest
│   ├── 03_json_to_markdown.py # JSON → Markdown converter
│   ├── 04_markdown_to_pdf.py  # Generate PDFs from Markdown
│   ├── 05_markdown_to_html.py # Generate browsable HTML site
│   ├── update_check.py        # Check for updates (git fetch)
│   ├── update_pull.py         # Download updates (git pull)
│   ├── update_status.py       # Show status (git status)
│   ├── common.py              # Shared rate limiter and request helpers
│   └── requirements.txt       # Python dependencies
│
├── tests/                     # Unit and integration tests
├── raw-json/                  # Original Apple JSON
├── markdown/                  # Markdown, one folder per framework
├── pdf/                       # Optional PDFs
├── html/                      # Optional HTML site
├── .docsync/                  # Update tracking metadata
│   ├── manifest.json          # All pages with ETags/hashes
│   ├── versions/              # Version snapshots
│   ├── changelog/             # Update changelogs
│   └── cache/                 # Update check cache
├── index.json                 # Discovery index
└── venv/                      # Python virtual environment
```

## Supported Frameworks

The following frameworks are supported by default:

| Framework | Description |
|-----------|-------------|
| **swift** | Swift Language Documentation |
| **swiftui** | SwiftUI Framework |
| **uikit** | UIKit Framework |
| **foundation** | Foundation Framework |
| **coredata** | Core Data Framework |
| **combine** | Combine Framework |
| **swiftdata** | SwiftData Framework |
| **coreml** | Core ML Framework |
| **mapkit** | MapKit Framework |
| **avfoundation** | AVFoundation Framework |

You can add more frameworks by editing `FRAMEWORK_ROOTS` in `scripts/01_discover_docs.py`.

## AI/LLM Integration

The Markdown output is optimized for AI processing:

- **YAML Frontmatter** - Structured metadata (title, role, platforms)
- **Clean Hierarchy** - Proper heading levels, lists, code blocks
- **Code Highlighting** - Syntax information preserved
- **No HTML** - Pure Markdown for easy parsing

### Known Limitations

- Links between pages don't resolve. Links in body text are written as raw `doc://` identifiers, and links under Topics point to paths that don't exist.
- Images (including their descriptions) and definition lists are left out. Use `raw-json/` if you need them.

### Example: Using with AI

```
Read the SwiftUI View documentation:
markdown/swiftui/view.md

Explain the main protocol requirements.
```

### Example: Vector Database Indexing

```python
import os
from pathlib import Path

# Load all markdown files
docs_dir = Path("markdown")
for md_file in docs_dir.rglob("*.md"):
    with open(md_file) as f:
        content = f.read()
        # Add to your vector database
        # vector_db.add(content, metadata={"source": str(md_file)})
```

## Storage Requirements

A full download of all default frameworks is estimated at 3-5 GB for JSON and Markdown together. This hasn't been verified.

## Rate Limiting & Performance

All scripts share one rate limiter, which spaces out requests across every concurrent download.

| Script | Default limit | Change with |
|--------|---------------|-------------|
| Discovery, download, and update pull | 5 requests/second | `--rate N` |
| Update check (HEAD requests only) | 10 requests/second | `--rate N` |

Raise the limit only if you're sure Apple's servers can take it.

If a request gets a 429 or a server error (5xx), or the network fails, the script pauses all requests and retries up to 5 times. It waits for the time in the server's `Retry-After` header, or else 10 seconds, doubling each time up to 2 minutes.

## Troubleshooting

### "Manifest file not found"

The manifest is created during the first download:

```bash
python scripts/02_download_json.py
```

### "No update check found"

Run an update check first:

```bash
python scripts/update_check.py
```

### Rate Limiting (429 errors)

The scripts retry automatically after a pause. If a script still reports failed pages:
- Wait 10-15 minutes
- Run the script again. Download and update pull skip pages they already have, and discovery can continue with the `--resume` flag.

### Pages listed twice (downloads from earlier versions)

Earlier versions listed most pages twice, under different capitalization, so a download requested each page twice. To clean up an existing download, run `python scripts/02_download_json.py` once. It merges the duplicate manifest entries without downloading anything again. Then run `03_json_to_markdown.py` again. For new downloads, discover again without `--resume`.

### `CERTIFICATE_VERIFY_FAILED`

Point Python at an up-to-date certificate bundle:

```bash
pip install certifi
export SSL_CERT_FILE="$(python -m certifi)"
```

### Missing Dependencies

```bash
source venv/bin/activate  # On Windows: venv\Scripts\activate
pip install -r scripts/requirements.txt
```

## Advanced Usage

### Test with Single Framework

For faster testing, download only one framework:

```bash
python scripts/01_discover_docs.py --frameworks swift
python scripts/02_download_json.py --frameworks swift
python scripts/03_json_to_markdown.py --frameworks swift
```

### Resume Interrupted Downloads

Discovery supports resume:

```bash
python scripts/01_discover_docs.py --resume
```

Download automatically skips pages that are already in the manifest.

### Framework-Specific Updates

```bash
python scripts/update_check.py --frameworks swiftui
python scripts/update_pull.py --frameworks swiftui
```

### Command Help

All scripts support `--help`:

```bash
python scripts/01_discover_docs.py --help
python scripts/02_download_json.py --help
python scripts/03_json_to_markdown.py --help
python scripts/04_markdown_to_pdf.py --help
python scripts/05_markdown_to_html.py --help
python scripts/update_check.py --help
python scripts/update_pull.py --help
python scripts/update_status.py --help
```

## Complete Documentation Archive

### Download All Frameworks (Overnight)

To download the complete Apple Developer Documentation for all frameworks:

```bash
# Full download sequence
python scripts/01_discover_docs.py
python scripts/02_download_json.py
python scripts/03_json_to_markdown.py
```

The number of pages and the time needed depend on what Apple publishes. Expect a long run.

**Run in background:**

```bash
# macOS/Linux - run overnight
nohup bash -c '
  python scripts/01_discover_docs.py && \
  python scripts/02_download_json.py && \
  python scripts/03_json_to_markdown.py
' > download.log 2>&1 &

# Keep Mac awake during download
caffeinate -i -t 86400 &

# Monitor progress
tail -f download.log
```

### Generate PDF Documentation

After downloading markdown files, generate searchable PDFs:

```bash
# Install pandoc (required for PDF generation)
brew install pandoc basictex  # macOS
# sudo apt-get install pandoc texlive-xetex  # Linux

# Generate PDFs (one per framework, recommended sizes)
python scripts/04_markdown_to_pdf.py --framework swift --max-files 500
python scripts/04_markdown_to_pdf.py --framework swiftui --max-files 300
python scripts/04_markdown_to_pdf.py --framework foundation --max-files 400
```

**PDF Features:**
- ✅ Auto-generated table of contents
- ✅ Syntax highlighting for code blocks
- ✅ Numbered sections
- ✅ Clickable web links (links between documentation pages don't work yet)
- ✅ Professional layout (1-inch margins, 10pt font)

**Output:** `pdf/<framework>_documentation.pdf`

**Recommended `--max-files` values** (built into the script):

| Framework | Files |
|-----------|-------|
| swift | 500 |
| uikit, foundation | 400 |
| swiftui | 300 |
| avfoundation | 250 |
| coredata, coreml | 200 |
| combine, mapkit | 150 |
| swiftdata | 100 |

`--max-files` takes the first files by folder depth and then by name. It doesn't select the most important pages, and a limited PDF doesn't cover the whole framework (SwiftData alone has over 500 pages). Without the flag, the script asks for confirmation before it includes more than the recommended number.

**Test with smaller subset first:**

```bash
# Generate a small test PDF (50 pages)
python scripts/04_markdown_to_pdf.py --framework swift --max-files 50
open pdf/swift_documentation.pdf
```

### Generate HTML Documentation

Create a browsable, searchable static HTML website:

```bash
# Generate HTML for all frameworks
python scripts/05_markdown_to_html.py

# Or specific frameworks only
python scripts/05_markdown_to_html.py --frameworks swift swiftui

# Open in browser
open html/index.html
```

**HTML Features:**
- ✅ Complete offline browsing
- ✅ Page title filter for each framework (not full-text search)
- ✅ Dark-styled code blocks (without syntax colors)
- ✅ Responsive design
- ✅ Fast navigation
- ✅ No server required

**Output:** `html/` directory with complete static website

## How It Works

### Documentation Discovery

1. Starts with framework root URLs (e.g., `swift.json`)
2. Recursively extracts references from `topicSections` and `references`
3. Builds complete documentation hierarchy
4. Saves to `index.json`

### JSON Download

1. Reads index from discovery step
2. Downloads each page with rate limiting
3. Stores ETag and content hash in manifest
4. Creates `.docsync/manifest.json` for update tracking

### Markdown Conversion

Converts Apple's JSON schema to Markdown:

```
JSON Structure          →  Markdown Output
═══════════════════════════════════════════
metadata                →  YAML frontmatter
primaryContentSections  →  Main content
├─ heading             →  ## Headers
├─ paragraph           →  Text paragraphs
├─ codeListing         →  ```swift code blocks
├─ unorderedList       →  - Bullet lists
├─ orderedList         →  1. Numbered lists
├─ table               →  Markdown tables
└─ aside               →  > Blockquotes
topicSections          →  ## Topics section
references             →  Internal links
```

### Update Detection

1. Checks ETags via HTTP HEAD requests
2. Compares with stored ETags in manifest
3. Only downloads changed pages
4. Generates changelog

## Maintenance

### Weekly/Monthly Updates

```bash
# Activate environment
source venv/bin/activate

# Check status
python scripts/update_status.py

# Check for updates
python scripts/update_check.py

# Download if available
python scripts/update_pull.py

# Review changes
cat .docsync/changelog/*.md
```

## Future Features

- [x] PDF generation (`04_markdown_to_pdf.py`) ✅
- [x] HTML documentation website (`05_markdown_to_html.py`) ✅
- [ ] Update history viewer (`update_history.py`)
- [ ] Version rollback (`update_rollback.py`)
- [ ] Swift Book integration
- [ ] Full-text search index for HTML
- [ ] Desktop app wrapper (Electron/Tauri)

## License & Disclaimer

This tool downloads publicly available Apple Developer Documentation for offline use.

**Important:**
- Documentation content © Apple Inc.
- For personal, non-commercial use only
- Download only what you need, to limit the load on Apple's servers
- Not affiliated with or endorsed by Apple

## Running the Tests

The tests use Python's built-in `unittest` and a mock copy of Apple's server, so they need no network access and no extra packages:

```bash
python -m unittest discover -s tests
```

They take about 15 seconds. `pytest tests` also works if you have pytest installed.

## Contributing

Contributions welcome! Areas for improvement:

- Additional framework support
- PDF generation templates
- Search functionality
- Performance optimizations
- Bug fixes

## Support

1. Check this README
2. Review script output for error messages
3. Use `--help` flag for script-specific documentation
4. Check existing issues

## Credits

Built with:
- [aiohttp](https://github.com/aio-libs/aiohttp) - Async HTTP
- [Python-Markdown](https://python-markdown.github.io/) - HTML generation
- [pandoc](https://pandoc.org/) - PDF generation (optional)
- [tqdm](https://github.com/tqdm/tqdm) - Progress bars
- [PyYAML](https://pyyaml.org/) - YAML processing

---

**Made for the developer community** 🚀
_Download once, reference forever_
