#!/usr/bin/env python3
"""A11ySweep: a page-wide accessibility audit for an HTML file or a URL.

Standard library only. Prints a report grouped by severity with the WCAG reference for each
finding, or JSON with --json. Exits 1 when errors are found, 2 when the input cannot be read.
"""
import argparse
import http.client
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from html.parser import HTMLParser

VERSION = '1.0.0'
MAX_BYTES = 5_000_000
MAX_DEPTH = 200
FETCH_SECONDS = 30
HTML_TYPES = ('text/html', 'application/xhtml+xml')
SEVERITY_ORDER = {'error': 0, 'warning': 1}

# rule id -> (severity, WCAG reference, short description)
RULES = {
    'img-alt': ('error', '1.1.1 Non-text Content (A)', 'Images need an alt attribute.'),
    'form-label': ('error', '1.3.1 Info and Relationships (A)', 'Form fields need a label.'),
    'html-lang': ('error', '3.1.1 Language of Page (A)', 'The page needs a lang attribute on <html>.'),
    'heading-order': ('warning', '1.3.1 Info and Relationships (A)', 'Heading levels should not skip.'),
    'empty-link': ('error', '2.4.4 Link Purpose, In Context (A)', 'Links need text or a label.'),
    'empty-button': ('error', '4.1.2 Name, Role, Value (A)', 'Buttons need text or a label.'),
    'duplicate-id': ('error', '4.1.1 Parsing (A, obsolete in WCAG 2.2)', 'An id must be unique on the page.'),
    'page-title': ('error', '2.4.2 Page Titled (A)', 'The page needs a non-empty <title>.'),
    'contrast': ('error', '1.4.3 Contrast, Minimum (AA)', 'Inline text colours need enough contrast.'),
    'table-headers': ('error', '1.3.1 Info and Relationships (A)', 'Data tables need header cells (<th>).'),
}

VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'}
SKIP_TEXT = {'script', 'style', 'title', 'head', 'noscript', 'template'}
# Opening <key> closes an open tag from the set (HTML optional end tags).
AUTOCLOSE = {
    'li': {'li'}, 'dt': {'dt', 'dd'}, 'dd': {'dt', 'dd'}, 'option': {'option'},
    'tr': {'td', 'th', 'tr'}, 'td': {'td', 'th'}, 'th': {'td', 'th'},
}
CLOSES_P = {'div', 'ul', 'ol', 'table', 'p', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'form', 'section', 'pre'}
NO_LABEL_TYPES = {'hidden', 'submit', 'reset', 'button', 'image'}
NAMED_COLORS = {
    'black': (0, 0, 0), 'white': (255, 255, 255), 'red': (255, 0, 0), 'green': (0, 128, 0),
    'blue': (0, 0, 255), 'yellow': (255, 255, 0), 'orange': (255, 165, 0), 'purple': (128, 0, 128),
    'gray': (128, 128, 128), 'grey': (128, 128, 128), 'silver': (192, 192, 192), 'navy': (0, 0, 128),
    'maroon': (128, 0, 0), 'lightgray': (211, 211, 211), 'lightgrey': (211, 211, 211),
    'darkgray': (169, 169, 169), 'darkgrey': (169, 169, 169), 'lime': (0, 255, 0), 'teal': (0, 128, 128),
}


@dataclass
class Issue:
    rule: str
    severity: str
    wcag: str
    message: str
    line: int
    element: str


class Node:
    __slots__ = ('tag', 'attrs', 'parent', 'content', 'line')

    def __init__(self, tag, attrs, parent, line):
        self.tag, self.attrs, self.parent, self.line = tag, attrs, parent, line
        self.content = []

    def children(self):
        return [c for c in self.content if isinstance(c, Node)]

    def ancestors(self):
        node = self.parent
        while node is not None:
            yield node
            node = node.parent

    def snippet(self, limit=90):
        attrs = ''.join(f' {k}="{v}"' if v != '' else f' {k}' for k, v in self.attrs.items())
        text = f'<{self.tag}{attrs}>'
        return text if len(text) <= limit else text[:limit - 3] + '...'


class TreeBuilder(HTMLParser):
    """Builds a small tolerant element tree and remembers the line of every start tag."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node('#root', {}, None, 1)
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        closes = AUTOCLOSE.get(tag, set())
        if tag in CLOSES_P:
            closes = closes | {'p'}
        while len(self.stack) > 1 and self.stack[-1].tag in closes:
            self.stack.pop()
        top = self.stack[-1]
        node = Node(tag, {k.lower(): (v or '') for k, v in attrs}, top, self.getpos()[0])
        top.content.append(node)
        # Past MAX_DEPTH the element is kept but not opened, so a hostile page cannot overflow the recursion limit.
        if tag not in VOID and len(self.stack) < MAX_DEPTH:
            self.stack.append(node)

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        if self.stack[-1].tag not in ('script', 'style'):
            self.stack[-1].content.append(data)


def parse_html(html):
    builder = TreeBuilder()
    builder.feed(html)
    builder.close()
    return builder.root


def walk(node):
    for child in node.children():
        yield child
        yield from walk(child)


def is_hidden(node):
    return 'hidden' in node.attrs or node.attrs.get('aria-hidden', '').strip().lower() == 'true'


def text_of(node):
    """Visible text of a node, with the alt text of images and the aria-label of children."""
    parts = []
    for c in node.content:
        if isinstance(c, str):
            parts.append(c)
        elif c.tag in ('script', 'style') or is_hidden(c):
            continue
        elif c.tag == 'img':
            parts.append(c.attrs.get('alt', ''))
        elif c.attrs.get('aria-label', '').strip():
            parts.append(c.attrs['aria-label'])
        else:
            parts.append(text_of(c))
    return ' '.join(' '.join(parts).split())


def accessible_name(node, by_id):
    ids = node.attrs.get('aria-labelledby', '').split()
    named = ' '.join(text_of(by_id[i]) for i in ids if i in by_id).strip()
    if named:
        return named
    if node.attrs.get('aria-label', '').strip():
        return node.attrs['aria-label'].strip()
    own = text_of(node)
    if own:
        return own
    return node.attrs.get('title', '').strip()


# ---------- colour and contrast ----------
def parse_color(value):
    v = value.strip().lower()
    if v in NAMED_COLORS:
        return NAMED_COLORS[v]
    m = re.fullmatch(r'#([0-9a-f]{3})', v)
    if m:
        return tuple(int(ch * 2, 16) for ch in m.group(1))
    m = re.fullmatch(r'#([0-9a-f]{6})', v)
    if m:
        return tuple(int(m.group(1)[i:i + 2], 16) for i in (0, 2, 4))
    m = re.fullmatch(r'rgb\(\s*(\d{1,3})\s*[, ]\s*(\d{1,3})\s*[, ]\s*(\d{1,3})\s*\)', v)
    if m and all(int(g) <= 255 for g in m.groups()):
        return tuple(int(g) for g in m.groups())
    return None


def luminance(rgb):
    def chan(c):
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (chan(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(fg, bg):
    hi, lo = sorted((luminance(fg), luminance(bg)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def hex_of(rgb):
    return '#%02x%02x%02x' % rgb


def style_props(style):
    props = {}
    for part in style.split(';'):
        if ':' in part:
            name, value = part.split(':', 1)
            props[name.strip().lower()] = value.strip()
    return props


def background_of(props):
    """Returns ('none', None), ('color', rgb) or ('unknown', None) for the inline background."""
    raw = props.get('background-color') or props.get('background')
    if raw is None:
        return 'none', None
    for token in re.findall(r'#[0-9a-fA-F]{3,6}|rgba?\([^)]*\)|[a-zA-Z]+', raw):
        rgb = parse_color(token)
        if rgb:
            return 'color', rgb
    return 'unknown', None


def font_px(props):
    m = re.fullmatch(r'([\d.]+)(px|pt)', props.get('font-size', '').strip().lower())
    if not m:
        return None
    return float(m.group(1)) * (4 / 3 if m.group(2) == 'pt' else 1)


def is_bold(node, props):
    weight = props.get('font-weight', '').strip().lower()
    if weight in ('bold', 'bolder') or (weight.isdigit() and int(weight) >= 700):
        return True
    return weight == '' and node.tag in ('b', 'strong', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6')


# ---------- checks ----------
class Audit:
    def __init__(self, html):
        self.root = parse_html(html)
        self.nodes = list(walk(self.root))
        self.by_id = {}
        for n in self.nodes:
            if n.attrs.get('id') and n.attrs['id'] not in self.by_id:
                self.by_id[n.attrs['id']] = n
        self.issues = []

    def add(self, rule, message, node=None, line=None):
        severity, wcag, _ = RULES[rule]
        self.issues.append(Issue(rule, severity, wcag, message, line or (node.line if node else 1),
                                 node.snippet() if node else ''))

    def run(self):
        for check in (self.check_lang, self.check_title, self.check_images, self.check_forms, self.check_headings,
                      self.check_links_buttons, self.check_duplicate_ids, self.check_contrast, self.check_tables):
            check()
        self.issues.sort(key=lambda i: (SEVERITY_ORDER[i.severity], i.line, i.rule))
        return self.issues

    def check_lang(self):
        html = next((n for n in self.nodes if n.tag == 'html'), None)
        if html is None:
            self.add('html-lang', 'The page has no <html> element, so no lang attribute.')
        elif not html.attrs.get('lang', '').strip():
            self.add('html-lang', '<html> has no lang attribute.' if 'lang' not in html.attrs
                     else '<html> has an empty lang attribute.', html)

    def check_title(self):
        title = next((n for n in self.nodes if n.tag == 'title'), None)
        if title is None:
            self.add('page-title', 'The page has no <title>.')
        elif not text_of(title):
            self.add('page-title', 'The <title> is empty.', title)

    def check_images(self):
        for n in self.nodes:
            if n.tag == 'img' and 'alt' not in n.attrs and n.attrs.get('role') not in ('presentation', 'none'):
                self.add('img-alt', 'Image has no alt attribute. Use alt="" if it is only decoration.', n)
            elif n.tag == 'input' and n.attrs.get('type', '').lower() == 'image' and not n.attrs.get('alt', '').strip():
                self.add('img-alt', 'Image button has no alt text.', n)
            elif n.tag == 'area' and 'href' in n.attrs and not n.attrs.get('alt', '').strip():
                self.add('img-alt', 'Image map area has no alt text.', n)

    def check_forms(self):
        label_for = {n.attrs['for'] for n in self.nodes if n.tag == 'label' and n.attrs.get('for')}
        for n in self.nodes:
            if n.tag not in ('input', 'select', 'textarea'):
                continue
            if n.tag == 'input' and n.attrs.get('type', 'text').lower() in NO_LABEL_TYPES:
                continue
            if accessible_name_without_content(n, self.by_id):
                continue
            if n.attrs.get('id') and n.attrs['id'] in label_for:
                continue
            if any(a.tag == 'label' for a in n.ancestors()):
                continue
            self.add('form-label', f'<{n.tag}> has no label. A placeholder is not a label.', n)

    def check_headings(self):
        prev = None
        for n in self.nodes:
            if re.fullmatch(r'h[1-6]', n.tag) and not is_hidden(n):
                level = int(n.tag[1])
                if prev is not None and level > prev + 1:
                    self.add('heading-order', f'Heading jumps from h{prev} to h{level}.', n)
                prev = level

    def check_links_buttons(self):
        for n in self.nodes:
            if is_hidden(n):
                continue
            if n.tag == 'a' and 'href' in n.attrs and not accessible_name(n, self.by_id):
                self.add('empty-link', 'Link has no text, label or image alt.', n)
            elif n.tag == 'button' or n.attrs.get('role') == 'button':
                if not accessible_name(n, self.by_id):
                    self.add('empty-button', 'Button has no text or label.', n)
            elif n.tag == 'input' and n.attrs.get('type', '').lower() == 'button':
                if not (n.attrs.get('value', '').strip() or accessible_name_without_content(n, self.by_id)):
                    self.add('empty-button', 'Button has no value or label.', n)

    def check_duplicate_ids(self):
        seen = {}
        for n in self.nodes:
            if n.attrs.get('id'):
                seen.setdefault(n.attrs['id'], []).append(n)
        for ident, group in seen.items():
            if len(group) > 1:
                lines = ', '.join(str(g.line) for g in group)
                self.add('duplicate-id', f'id "{ident}" is used {len(group)} times (lines {lines}).', group[1])

    def check_contrast(self):
        for n in self.nodes:
            if n.tag in SKIP_TEXT or is_hidden(n) or any(a.tag in SKIP_TEXT for a in n.ancestors()):
                continue
            if not any(isinstance(c, str) and c.strip() for c in n.content):
                continue
            fg_state, bg_state, size, bold = None, None, None, None
            explicit = False
            for node in [n, *n.ancestors()]:
                if node.tag == '#root':
                    break
                props = style_props(node.attrs.get('style', ''))
                if fg_state is None and 'color' in props:
                    fg_state = parse_color(props['color']) or 'unknown'
                    explicit = True
                if bg_state is None:
                    kind, rgb = background_of(props)
                    if kind != 'none':
                        bg_state = rgb or 'unknown'
                        explicit = True
                if size is None:
                    size = font_px(props)
                if bold is None and (is_bold(node, props) or props.get('font-weight')):
                    bold = is_bold(node, props)
            if not explicit or 'unknown' in (fg_state, bg_state):
                continue
            fg, bg = fg_state or (0, 0, 0), bg_state or (255, 255, 255)
            size = size or 16.0
            large = size >= 24 or (bool(bold) and size >= 18.66)
            need = 3.0 if large else 4.5
            ratio = contrast_ratio(fg, bg)
            if ratio < need:
                self.add('contrast', f'Text contrast is {ratio:.2f}:1, needs {need}:1 ({hex_of(fg)} on {hex_of(bg)}).', n)

    def check_tables(self):
        for n in self.nodes:
            if n.tag != 'table' or n.attrs.get('role') in ('presentation', 'none'):
                continue
            if not any(d.tag == 'th' for d in walk(n)):
                self.add('table-headers', 'Table has no header cells (<th>).', n)


def accessible_name_without_content(node, by_id):
    """Name from aria-labelledby, aria-label or title only (for form fields, whose content is not a name)."""
    ids = node.attrs.get('aria-labelledby', '').split()
    if any(text_of(by_id[i]) for i in ids if i in by_id):
        return True
    return bool(node.attrs.get('aria-label', '').strip() or node.attrs.get('title', '').strip())


# ---------- input and output ----------
class WebOnlyRedirects(urllib.request.HTTPRedirectHandler):
    """Follow redirects to http and https only (urllib would also follow ftp)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not re.match(r'^https?://', newurl, re.I):
            fp.close()
            # URLError, not HTTPError: an HTTPError built without a response crashes on close() in Python 3.8
            raise urllib.error.URLError('redirect to a non-web address is not followed')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def read_limited(resp, source):
    """Read up to MAX_BYTES + 1 bytes, giving up after FETCH_SECONDS in total (a slow drip must not hang the audit)."""
    deadline = time.monotonic() + FETCH_SECONDS
    chunks, size = [], 0
    while size <= MAX_BYTES:
        chunk = resp.read1(min(65536, MAX_BYTES + 1 - size))  # read1 returns what has arrived instead of waiting for a full block
        if not chunk:
            break
        chunks.append(chunk)
        size += len(chunk)
        if time.monotonic() > deadline:
            raise OSError(f'took longer than {FETCH_SECONDS} s')
    return b''.join(chunks)


def load_source(source):
    """Returns (html, label). Raises OSError or ValueError with a plain message."""
    if source == '-':
        return sys.stdin.read(), 'stdin'
    if re.match(r'^https?://', source, re.I):
        req = urllib.request.Request(source, headers={'User-Agent': f'A11ySweep/{VERSION}'})
        opener = urllib.request.build_opener(WebOnlyRedirects)
        try:
            with opener.open(req, timeout=15) as resp:
                ctype = resp.headers.get_content_type() if resp.headers.get('Content-Type') else ''
                if ctype and ctype not in HTML_TYPES:
                    raise ValueError(f'{source} is not HTML (content type {ctype})')
                charset = resp.headers.get_content_charset() or 'utf-8'
                raw = read_limited(resp, source)
                expected = resp.headers.get('Content-Length', '')
        except (OSError, http.client.HTTPException) as err:
            if isinstance(err, urllib.error.HTTPError):
                err.close()  # release the response held by the error
            reason = ' '.join(str(getattr(err, 'reason', None) or err).split())  # one line, whatever urllib says
            raise OSError(f'cannot fetch {source}: {reason}')
        if expected.isdigit() and len(raw) < int(expected) and len(raw) <= MAX_BYTES:
            raise OSError(f'cannot fetch {source}: the connection closed after {len(raw)} of {expected} bytes')
        if len(raw) > MAX_BYTES:
            raise ValueError(f'{source} is larger than {MAX_BYTES // 1_000_000} MB')
        try:
            return raw.decode(charset, errors='replace'), source
        except LookupError:
            return raw.decode('utf-8', errors='replace'), source
    if re.match(r'^[a-z][a-z0-9+.-]*://', source, re.I):
        raise ValueError('only http, https and local file paths are supported')
    with open(source, 'rb') as fh:
        raw = fh.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError(f'{source} is larger than {MAX_BYTES // 1_000_000} MB')
    if b'\x00' in raw[:1024]:
        raise ValueError(f'{source} looks like a binary file, not HTML')
    return raw.decode('utf-8', errors='replace'), source


def summarize(issues):
    errors = sum(1 for i in issues if i.severity == 'error')
    warnings = sum(1 for i in issues if i.severity == 'warning')
    return {'errors': errors, 'warnings': warnings, 'total': len(issues)}


CONTROL_CHARS = re.compile(r'[\x00-\x08\x0b-\x1f\x7f-\x9f]')


def clean(text):
    """Replaces control and invisible format characters so a page cannot disguise or inject terminal output."""
    text = CONTROL_CHARS.sub('?', text)
    return ''.join('?' if unicodedata.category(c) == 'Cf' or c in '\u2028\u2029' else c for c in text)


def render_text(label, issues):
    lines = [f'A11ySweep report for {clean(label)}', '']
    if not issues:
        lines.append('No issues found.')
    for severity, title in (('error', 'ERRORS'), ('warning', 'WARNINGS')):
        group = [i for i in issues if i.severity == severity]
        if not group:
            continue
        lines.append(f'{title} ({len(group)})')
        for i in group:
            lines.append(f'  [{i.rule}] line {i.line}: {clean(i.message)}')
            if i.element:
                lines.append(f'      {clean(i.element)}')
            lines.append(f'      WCAG {i.wcag}')
        lines.append('')
    s = summarize(issues)
    lines.append(f"Summary: {s['errors']} error{'' if s['errors'] == 1 else 's'}, "
                 f"{s['warnings']} warning{'' if s['warnings'] == 1 else 's'}")
    return '\n'.join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(prog='a11ysweep', description='Page-wide accessibility audit for an HTML file or URL.')
    ap.add_argument('source', nargs='?', help='HTML file, http(s) URL, or - for stdin')
    ap.add_argument('--json', action='store_true', help='print the report as JSON')
    ap.add_argument('--fail-on', choices=['error', 'warning'], default='error',
                    help='lowest severity that makes the exit code 1 (default error)')
    ap.add_argument('--list-rules', action='store_true', help='list the checks and exit')
    ap.add_argument('--version', action='version', version=f'a11ysweep {VERSION}')
    args = ap.parse_args(argv)

    if args.list_rules:
        for rule, (severity, wcag, desc) in RULES.items():
            print(f'{rule:<14} {severity:<8} WCAG {wcag}  {desc}')
        return 0
    if not args.source:
        ap.error('give an HTML file, a URL, or - for stdin')

    try:
        html, label = load_source(args.source)
    except (OSError, ValueError) as err:
        print(f'a11ysweep: {clean(str(err))}', file=sys.stderr)
        return 2

    issues = Audit(html).run()
    if args.json:
        out = json.dumps({'source': label, 'summary': summarize(issues), 'issues': [asdict(i) for i in issues]}, indent=2)
    else:
        out = render_text(label, issues)
    try:
        sys.stdout.write(out + '\n')
        sys.stdout.flush()
    except BrokenPipeError:
        # The reader (head, less) went away. Stop quietly and keep Python from complaining at exit.
        try:
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        except (OSError, ValueError):
            pass
    s = summarize(issues)
    failing = s['errors'] + (s['warnings'] if args.fail_on == 'warning' else 0)
    return 1 if failing else 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print('a11ysweep: interrupted', file=sys.stderr)
        sys.exit(130)
