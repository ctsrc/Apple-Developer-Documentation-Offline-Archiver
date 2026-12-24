#!/usr/bin/env python3
"""
Apple Documentation JSON to Markdown Converter
Converts Apple's JSON documentation format to AI-readable Markdown
"""

import json
import posixpath
import yaml
from pathlib import Path
from typing import Dict, List, Any
from tqdm import tqdm
import argparse
import re

from common import doc_path_from_link


class AppleDocConverter:
    """Converts Apple's JSON documentation to Markdown"""

    def __init__(self, base_dir: Path):
        self.base_dir = Path(base_dir)
        self.raw_json_dir = self.base_dir / 'raw-json'
        self.markdown_dir = self.base_dir / 'markdown'
        self.docsync_dir = self.base_dir / '.docsync'

        # Create markdown directory
        self.markdown_dir.mkdir(parents=True, exist_ok=True)

        # The page being converted, used to build links
        self.current_path = ''
        self.references: Dict = {}

        # Stats
        self.stats = {
            'converted': 0,
            'failed': 0,
            'skipped': 0,
        }

    def load_manifest(self) -> Dict:
        """Load the manifest"""
        manifest_file = self.docsync_dir / 'manifest.json'
        with open(manifest_file, 'r') as f:
            return json.load(f)

    def convert_inline_content(self, content: Any) -> str:
        """Convert inline content to Markdown"""
        if isinstance(content, str):
            return content

        if isinstance(content, list):
            result = []
            for item in content:
                if isinstance(item, str):
                    result.append(item)
                elif isinstance(item, dict):
                    if item.get('type') == 'codeVoice':
                        result.append(f"`{item.get('code', '')}`")
                    elif item.get('type') == 'emphasis':
                        inner = self.convert_inline_content(item.get('inlineContent', []))
                        result.append(f"*{inner}*")
                    elif item.get('type') == 'strong':
                        inner = self.convert_inline_content(item.get('inlineContent', []))
                        result.append(f"**{inner}**")
                    elif item.get('type') == 'reference':
                        # Internal reference
                        identifier = item.get('identifier', '')
                        result.append(f"[{identifier}]({identifier})")
                    elif item.get('type') == 'text':
                        result.append(item.get('text', ''))
                    else:
                        # Fallback
                        result.append(self.convert_inline_content(item.get('inlineContent', [])))
            return ''.join(result)

        return str(content)

    def convert_paragraph(self, para: Dict) -> str:
        """Convert a paragraph to Markdown"""
        inline_content = para.get('inlineContent', [])
        return self.convert_inline_content(inline_content) + '\n\n'

    def convert_heading(self, heading: Dict, level: int = 2) -> str:
        """Convert a heading to Markdown"""
        # Apple's JSON puts a heading's words in 'text'
        text = heading.get('text') or self.convert_inline_content(heading.get('inlineContent', []))
        return f"{'#' * level} {text}\n\n"

    def convert_code_listing(self, code: Dict) -> str:
        """Convert a code listing to Markdown"""
        syntax = code.get('syntax', '')
        code_lines = code.get('code', [])

        if isinstance(code_lines, list):
            code_text = '\n'.join(code_lines)
        else:
            code_text = str(code_lines)

        return f"```{syntax}\n{code_text}\n```\n\n"

    def convert_unordered_list(self, list_data: Dict) -> str:
        """Convert an unordered list to Markdown"""
        items = list_data.get('items', [])
        result = []

        for item in items:
            content = item.get('content', [])
            text = self.convert_content_sections(content, inline=True)
            result.append(f"- {text.strip()}\n")

        return ''.join(result) + '\n'

    def convert_ordered_list(self, list_data: Dict) -> str:
        """Convert an ordered list to Markdown"""
        items = list_data.get('items', [])
        result = []

        for i, item in enumerate(items, 1):
            content = item.get('content', [])
            text = self.convert_content_sections(content, inline=True)
            result.append(f"{i}. {text.strip()}\n")

        return ''.join(result) + '\n'

    def convert_aside(self, aside: Dict) -> str:
        """Convert an aside/note to Markdown"""
        style = aside.get('style', 'note')
        content = aside.get('content', [])
        text = self.convert_content_sections(content, inline=True)

        return f"> **{style.upper()}:** {text.strip()}\n\n"

    def convert_table(self, table: Dict) -> str:
        """Convert a table to Markdown

        In Apple's JSON, 'header' is a string ("row", "column", "both", or
        "none"), and each row is a list of cells, each a list of blocks.
        """
        rows = []
        for row in table.get('rows', []):
            cells = []
            for cell in row:
                text = self.convert_content_sections(cell, inline=True)
                cells.append(text.replace('\n', ' ').replace('|', '\\|'))
            rows.append(cells)

        if not rows:
            return ''

        width = max(len(row) for row in rows)
        if table.get('header') in ('row', 'both'):
            header, body = rows[0], rows[1:]
        else:
            header, body = [''] * width, rows

        lines = [header, ['---'] * width] + body
        return ''.join(f"| {' | '.join(line)} |\n" for line in lines) + '\n'

    def link_to(self, identifier: str) -> str:
        """A Markdown link to the page an identifier refers to"""
        reference = self.references.get(identifier, {})
        url = reference.get('url', '')
        title = reference.get('title') or identifier.rstrip('/').split('/')[-1]
        path = doc_path_from_link(url or identifier)
        if path:
            target = posixpath.relpath(f'{path}.md', posixpath.dirname(self.current_path) or '.')
        elif url.startswith('/'):
            target = f'https://developer.apple.com{url}'
        else:
            target = url or identifier
        return f"[{title}](<{target}>)"

    def convert_links(self, identifiers: List[str]) -> str:
        """Convert a list of page identifiers to a list of links"""
        return ''.join(f"- {self.link_to(i)}\n" for i in identifiers) + '\n'

    def convert_step(self, step: Dict) -> str:
        """Convert a tutorial step, with its code file if it has one"""
        result = self.convert_content_sections(step.get('content') or [])
        code = self.references.get(step.get('code') or '', {})
        if code.get('content'):
            result += f"`{code.get('fileName', '')}`\n\n"
            result += self.convert_code_listing({'syntax': code.get('syntax', ''), 'code': code['content']})
        return result + self.convert_content_sections(step.get('caption') or [])

    def convert_tutorial_section(self, section: Dict) -> str:
        """Convert one entry of 'sections', where tutorial pages keep their text"""
        def blocks(source, key='content'):
            return self.convert_content_sections(source.get(key) or [])

        kind = section.get('kind')
        result = ''
        if kind == 'hero':
            result += blocks(section)
            if section.get('estimatedTimeInMinutes'):
                result += f"**Estimated time:** {section['estimatedTimeInMinutes']} minutes\n\n"
        elif kind == 'tasks':
            for task in section.get('tasks', []):
                result += f"## {task.get('title', '')}\n\n"
                for part in task.get('contentSection', []):
                    result += blocks(part)
                number = 0
                for item in task.get('stepsSection', []):
                    # Ordinary text can sit between the numbered steps
                    if item.get('type') == 'step':
                        number += 1
                        result += f"### Step {number}\n\n" + self.convert_step(item)
                    else:
                        result += self.convert_content_sections([item])
        elif kind == 'assessments':
            result += "## Check Your Understanding\n\n"
            for number, assessment in enumerate(section.get('assessments', []), 1):
                result += f"### Question {number}\n\n"
                result += blocks(assessment, 'title') + blocks(assessment)
                for choice in assessment.get('choices', []):
                    verdict = 'Correct' if choice.get('isCorrect') else 'Incorrect'
                    result += f"**{verdict} choice:**\n\n"
                    result += blocks(choice) + blocks(choice, 'justification')
        elif kind in ('volume', 'resources'):
            if section.get('name'):
                result += f"## {section['name']}\n\n"
            result += blocks(section)
            for chapter in section.get('chapters', []):
                result += f"### {chapter.get('name', '')}\n\n" + blocks(chapter)
                result += self.convert_links(chapter.get('tutorials', []))
            for tile in section.get('tiles', []):
                result += f"### {tile.get('title', '')}\n\n" + blocks(tile)
        return result

    def convert_field(self, field: Dict) -> str:
        """One parameter, property, response or value of a REST API page"""
        name = field.get('name') or ' '.join(str(field[k]) for k in ('status', 'reason') if field.get(k))
        tokens = field.get('type') if isinstance(field.get('type'), list) else []
        type_name = ''.join(t.get('text', '') for t in tokens)
        notes = [f"`{type_name}`"] if type_name else []
        if field.get('mimeType'):
            notes.append(field['mimeType'])
        if field.get('required'):
            notes.append('required')
        text = self.convert_content_sections(field.get('content') or [], inline=True)

        line = f"- **{name or 'Value'}**"
        if notes:
            line += f" ({', '.join(notes)})"
        return line + (f": {text}" if text else '') + '\n'

    def convert_content_sections(self, sections: List[Dict], inline: bool = False) -> str:
        """Convert content sections to Markdown"""
        result = []

        for section in sections:
            section_type = section.get('type')

            if section_type == 'paragraph':
                result.append(self.convert_paragraph(section))
            elif section_type == 'heading':
                level = section.get('level', 2)
                result.append(self.convert_heading(section, level))
            elif section_type == 'codeListing':
                result.append(self.convert_code_listing(section))
            elif section_type == 'unorderedList':
                result.append(self.convert_unordered_list(section))
            elif section_type == 'orderedList':
                result.append(self.convert_ordered_list(section))
            elif section_type == 'aside':
                result.append(self.convert_aside(section))
            elif section_type == 'table':
                result.append(self.convert_table(section))
            elif section_type == 'links':
                result.append(self.convert_links(section.get('items', [])))
            elif section_type == 'row':
                for column in section.get('columns', []):
                    result.append(self.convert_content_sections(column.get('content', [])))
            elif section_type == 'tabNavigator':
                for tab in section.get('tabs', []):
                    result.append(f"**{tab.get('title', '')}**\n\n")
                    result.append(self.convert_content_sections(tab.get('content', [])))
            elif section_type == 'termList':
                for item in section.get('items', []):
                    term = self.convert_inline_content(item.get('term', {}).get('inlineContent', []))
                    definition = item.get('definition', {}).get('content', [])
                    result.append(f"- **{term}**: {self.convert_content_sections(definition, inline=True)}\n")
                result.append('\n')
            else:
                # Unknown type - try to extract text
                if 'inlineContent' in section:
                    result.append(self.convert_inline_content(section['inlineContent']) + '\n\n')
                elif isinstance(section.get('content'), list):
                    result.append(self.convert_content_sections(section['content']))

        text = ''.join(result)
        if inline:
            return text.replace('\n\n', ' ').strip()
        return text

    def convert_topics(self, topic_sections: List[Dict]) -> str:
        """Convert topic sections to Markdown"""
        if not topic_sections:
            return ''

        result = ['## Topics\n\n']

        for section in topic_sections:
            title = section.get('title', 'Related')
            identifiers = section.get('identifiers', [])

            if identifiers:
                result.append(f"### {title}\n\n")
                for identifier in identifiers:
                    # Create relative link
                    link = identifier.replace('doc://', '').replace('documentation/', '')
                    title_text = identifier.split('/')[-1]
                    result.append(f"- [{title_text}](../{link}.md)\n")
                result.append('\n')

        return ''.join(result)

    def generate_frontmatter(self, metadata: Dict) -> str:
        """Generate YAML frontmatter"""
        frontmatter = {
            'title': metadata.get('title', ''),
            'role': metadata.get('role', ''),
            'platforms': metadata.get('platforms', []),
            'modules': metadata.get('modules', []),
        }

        # Add optional fields
        if 'required' in metadata:
            frontmatter['required'] = metadata['required']
        if 'roleHeading' in metadata:
            frontmatter['roleHeading'] = metadata['roleHeading']

        yaml_str = yaml.dump(frontmatter, default_flow_style=False, allow_unicode=True)
        return f"---\n{yaml_str}---\n\n"

    def convert_json_to_markdown(self, json_path: Path) -> str:
        """Convert a JSON documentation file to Markdown"""
        with open(json_path, 'r') as f:
            data = json.load(f)
        self.references = data.get('references', {})

        # Generate frontmatter
        metadata = data.get('metadata', {})
        markdown = self.generate_frontmatter(metadata)

        # Add title
        title = metadata.get('title', '')
        if title:
            markdown += f"# {title}\n\n"

        # Add abstract
        abstract = data.get('abstract', [])
        if abstract:
            markdown += self.convert_content_sections(abstract)

        # Add primary content sections
        primary_sections = data.get('primaryContentSections', [])
        for section in primary_sections:
            kind = section.get('kind')

            if kind == 'content':
                content = section.get('content', [])
                markdown += self.convert_content_sections(content)

            elif kind == 'declarations':
                markdown += "## Declaration\n\n"
                declarations = section.get('declarations', [])
                for decl in declarations:
                    platforms = decl.get('platforms', [])
                    tokens = decl.get('tokens', [])

                    if platforms:
                        markdown += f"**Platforms:** {', '.join(platforms)}\n\n"

                    # Convert tokens to code
                    code = ''.join([t.get('text', '') for t in tokens])
                    markdown += f"```swift\n{code}\n```\n\n"

            elif kind == 'parameters':
                markdown += "## Parameters\n\n"
                parameters = section.get('parameters', [])
                for param in parameters:
                    name = param.get('name', '')
                    content = param.get('content', [])
                    param_text = self.convert_content_sections(content, inline=True)
                    markdown += f"- **{name}**: {param_text}\n"
                markdown += '\n'

            elif kind == 'returns':
                markdown += "## Return Value\n\n"
                content = section.get('content', [])
                markdown += self.convert_content_sections(content)

            # REST API and property list pages
            elif kind == 'restEndpoint':
                url = ''.join(t.get('text', '') for t in section.get('tokens', []))
                markdown += f"## {section.get('title', 'URL')}\n\n```\n{url}\n```\n\n"

            elif kind in ('restParameters', 'restHeaders', 'restCookies', 'restBody',
                          'restResponses', 'properties', 'possibleValues'):
                markdown += f"## {section.get('title') or kind}\n\n"
                fields = section.get('items') or section.get('values') or [section]
                markdown += ''.join(self.convert_field(field) for field in fields) + '\n'

            elif kind == 'details':
                details = section.get('details', {})
                markdown += f"## {section.get('title', 'Details')}\n\n"
                if details.get('name'):
                    markdown += f"- **Key:** `{details['name']}`\n"
                types = ', '.join(v.get('baseType', '') + (' array' if v.get('arrayMode') else '')
                                  for v in details.get('value', []))
                if types:
                    markdown += f"- **Type:** {types}\n"
                markdown += '\n'

            elif kind == 'mentions':
                markdown += "## Mentioned In\n\n" + self.convert_links(section.get('mentions', []))

        # Tutorial pages
        for section in data.get('sections', []):
            markdown += self.convert_tutorial_section(section)

        # Add topics
        topic_sections = data.get('topicSections', [])
        if topic_sections:
            markdown += self.convert_topics(topic_sections)

        # Add see also
        see_also = data.get('seeAlsoSections', [])
        if see_also:
            markdown += "## See Also\n\n"
            for section in see_also:
                identifiers = section.get('identifiers', [])
                for identifier in identifiers:
                    link = identifier.replace('doc://', '').replace('documentation/', '')
                    title_text = identifier.split('/')[-1]
                    markdown += f"- [{title_text}](../{link}.md)\n"
            markdown += '\n'

        return markdown

    def convert_all(self, frameworks: List[str] = None):
        """Convert all JSON files to Markdown"""
        manifest = self.load_manifest()

        # Filter by frameworks if specified
        if frameworks:
            pages_to_convert = {
                k: v for k, v in manifest.items()
                if any(k == fw or k.startswith(f'{fw}/') for fw in frameworks)
            }
        else:
            pages_to_convert = manifest

        print(f"\nConverting {len(pages_to_convert)} pages to Markdown...")

        with tqdm(total=len(pages_to_convert), desc="Converting") as pbar:
            for doc_path, metadata in pages_to_convert.items():
                try:
                    json_path = self.base_dir / metadata['local_path']

                    if not json_path.exists():
                        print(f"\nWarning: JSON file not found: {json_path}")
                        self.stats['skipped'] += 1
                        pbar.update(1)
                        continue

                    # Convert to Markdown
                    self.current_path = doc_path
                    markdown = self.convert_json_to_markdown(json_path)

                    # Save Markdown file
                    md_path = self.markdown_dir / f'{doc_path}.md'
                    md_path.parent.mkdir(parents=True, exist_ok=True)

                    with open(md_path, 'w', encoding='utf-8') as f:
                        f.write(markdown)

                    self.stats['converted'] += 1

                except Exception as e:
                    print(f"\nError converting {doc_path}: {e}")
                    self.stats['failed'] += 1

                pbar.update(1)

        # Print stats
        print("\n" + "="*60)
        print("Conversion Statistics:")
        print(f"  Successfully converted: {self.stats['converted']}")
        print(f"  Failed: {self.stats['failed']}")
        print(f"  Skipped: {self.stats['skipped']}")
        print("="*60)


def main():
    parser = argparse.ArgumentParser(description='Convert Apple documentation JSON to Markdown')
    parser.add_argument('--frameworks', nargs='+', help='Frameworks to convert (default: all)')
    parser.add_argument('--base-dir', default='.', help='Base directory (default: project directory)')

    args = parser.parse_args()

    base_dir = Path(__file__).parent.parent / args.base_dir if args.base_dir == '.' else Path(args.base_dir)

    # Check if manifest exists
    manifest_file = base_dir / '.docsync' / 'manifest.json'
    if not manifest_file.exists():
        print(f"Error: Manifest file not found: {manifest_file}")
        print("Please run 02_download_json.py first to download the documentation")
        return

    converter = AppleDocConverter(base_dir=base_dir)
    converter.convert_all(frameworks=args.frameworks)

    print("\nConversion complete!")
    print(f"Markdown files saved to: {converter.markdown_dir}")
    print("\nNext steps:")
    print("  1. Browse the Markdown files in the 'markdown/' directory")
    print("  2. Optionally run 04_markdown_to_pdf.py to generate PDFs")
    print("  3. Use update_check.py to check for documentation updates")


if __name__ == '__main__':
    main()
