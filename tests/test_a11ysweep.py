import contextlib
import http.server
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import a11ysweep as a  # noqa: E402

SAMPLES = os.path.join(ROOT, 'samples')


def audit(body, head='<title>T</title>', lang='en'):
    html = f'<!DOCTYPE html><html lang="{lang}"><head>{head}</head><body>{body}</body></html>'
    return a.Audit(html).run()


def rules(issues):
    return [i.rule for i in issues]


def run_cli(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = a.main(argv)
        except SystemExit as exit_:
            code = exit_.code
    return code, out.getvalue(), err.getvalue()


class ContrastMath(unittest.TestCase):
    def test_black_on_white_is_21(self):
        self.assertAlmostEqual(a.contrast_ratio((0, 0, 0), (255, 255, 255)), 21.0, places=2)

    def test_known_grey_values(self):
        self.assertAlmostEqual(a.contrast_ratio((0x77, 0x77, 0x77), (255, 255, 255)), 4.48, places=2)
        self.assertAlmostEqual(a.contrast_ratio((0x76, 0x76, 0x76), (255, 255, 255)), 4.54, places=2)

    def test_parse_color(self):
        self.assertEqual(a.parse_color('#fff'), (255, 255, 255))
        self.assertEqual(a.parse_color('#0a5c36'), (10, 92, 54))
        self.assertEqual(a.parse_color('rgb(1, 2, 3)'), (1, 2, 3))
        self.assertEqual(a.parse_color('Navy'), (0, 0, 128))
        self.assertIsNone(a.parse_color('rgba(0,0,0,0.5)'))
        self.assertIsNone(a.parse_color('var(--ink)'))


class Checks(unittest.TestCase):
    def test_image_without_alt(self):
        self.assertEqual(rules(audit('<img src="a.png">')), ['img-alt'])

    def test_image_with_alt_or_empty_alt_is_fine(self):
        self.assertEqual(audit('<img src="a.png" alt="A"><img src="b.png" alt="">'), [])

    def test_input_without_label(self):
        self.assertEqual(rules(audit('<input type="text" placeholder="Name">')), ['form-label'])

    def test_input_label_forms_are_accepted(self):
        body = ('<label for="a">A</label><input id="a">'
                '<label>B <input name="b"></label>'
                '<input aria-label="C"><input title="D">'
                '<span id="e">E</span><input aria-labelledby="e">'
                '<input type="hidden"><input type="submit">')
        self.assertEqual(audit(body), [])

    def test_select_and_textarea_need_labels(self):
        self.assertEqual(rules(audit('<select></select><textarea></textarea>')), ['form-label', 'form-label'])

    def test_missing_and_empty_lang(self):
        self.assertEqual(rules(audit('<p>x</p>', lang='')), ['html-lang'])
        html = '<html><head><title>T</title></head><body><p>x</p></body></html>'
        self.assertEqual(rules(a.Audit(html).run()), ['html-lang'])

    def test_fragment_without_html_element(self):
        self.assertIn('html-lang', rules(a.Audit('<title>T</title><p>x</p>').run()))

    def test_heading_skip_is_a_warning(self):
        issues = audit('<h1>A</h1><h3>B</h3>')
        self.assertEqual(rules(issues), ['heading-order'])
        self.assertEqual(issues[0].severity, 'warning')

    def test_heading_going_back_up_is_fine(self):
        self.assertEqual(audit('<h1>A</h1><h2>B</h2><h3>C</h3><h2>D</h2><h3>E</h3>'), [])

    def test_empty_link_and_button(self):
        self.assertEqual(sorted(rules(audit('<a href="/x"></a><button></button>'))), ['empty-button', 'empty-link'])

    def test_link_and_button_names(self):
        body = ('<a href="/a">Text</a><a href="/b" aria-label="B"></a><a href="/c"><img src="c.png" alt="C"></a>'
                '<button>Go</button><button title="Close"></button><a name="anchor"></a>')
        self.assertEqual(audit(body), [])

    def test_link_with_image_without_alt_reports_both(self):
        self.assertEqual(sorted(rules(audit('<a href="/x"><img src="x.png"></a>'))), ['empty-link', 'img-alt'])

    def test_duplicate_ids_reported_once(self):
        issues = audit('<div id="a"></div><div id="a"></div><div id="a"></div><div id="b"></div>')
        self.assertEqual(rules(issues), ['duplicate-id'])
        self.assertIn('3 times', issues[0].message)

    def test_missing_and_empty_title(self):
        self.assertEqual(rules(audit('<p>x</p>', head='')), ['page-title'])
        self.assertEqual(rules(audit('<p>x</p>', head='<title>  </title>')), ['page-title'])

    def test_low_contrast_inline_style(self):
        issues = audit('<p style="color:#999;background:#fff">x</p>')
        self.assertEqual(rules(issues), ['contrast'])
        self.assertIn('2.85:1', issues[0].message)

    def test_good_contrast_passes(self):
        self.assertEqual(audit('<p style="color:#000;background:#fff">x</p>'), [])

    def test_contrast_inherits_from_parent_style(self):
        self.assertEqual(rules(audit('<div style="color:#aaa"><p>x</p></div>')), ['contrast'])

    def test_large_text_needs_only_3_to_1(self):
        small = audit('<p style="color:#888;background:#fff">x</p>')
        large = audit('<p style="color:#888;background:#fff;font-size:28px">x</p>')
        self.assertEqual(rules(small), ['contrast'])
        self.assertEqual(large, [])

    def test_unknown_colours_are_skipped(self):
        self.assertEqual(audit('<p style="color:var(--ink);background:#fff">x</p>'), [])

    def test_no_inline_colours_means_no_contrast_check(self):
        self.assertEqual(audit('<p>x</p>'), [])

    def test_table_without_headers(self):
        self.assertEqual(rules(audit('<table><tr><td>1</td></tr></table>')), ['table-headers'])

    def test_table_with_headers_or_presentation_role(self):
        self.assertEqual(audit('<table><tr><th>A</th></tr><tr><td>1</td></tr></table>'), [])
        self.assertEqual(audit('<table role="presentation"><tr><td>1</td></tr></table>'), [])

    def test_hidden_content_is_ignored_for_names(self):
        self.assertEqual(rules(audit('<a href="/x"><span aria-hidden="true">Go</span></a>')), ['empty-link'])

    def test_optional_end_tags_do_not_break_the_tree(self):
        body = '<ul><li>One<li><a href="/x">Two</a></ul><p>a<p>b'
        self.assertEqual(audit(body), [])

    def test_issues_carry_line_numbers(self):
        issues = a.Audit('<!DOCTYPE html>\n<html lang="en">\n<head><title>T</title></head>\n<body>\n<img src="x.png">\n</body></html>').run()
        self.assertEqual(issues[0].line, 5)


class SampleFiles(unittest.TestCase):
    def test_sample_has_the_known_issues(self):
        html, _ = a.load_source(os.path.join(SAMPLES, 'sample.html'))
        found = {}
        for i in a.Audit(html).run():
            found[i.rule] = found.get(i.rule, 0) + 1
        self.assertEqual(found, {
            'html-lang': 1, 'page-title': 1, 'img-alt': 2, 'contrast': 1, 'empty-link': 2, 'form-label': 1,
            'empty-button': 1, 'duplicate-id': 1, 'table-headers': 1, 'heading-order': 1,
        })

    def test_clean_sample_has_no_issues(self):
        html, _ = a.load_source(os.path.join(SAMPLES, 'clean.html'))
        self.assertEqual(a.Audit(html).run(), [])


class Cli(unittest.TestCase):
    def test_exit_1_on_errors(self):
        code, out, _ = run_cli([os.path.join(SAMPLES, 'sample.html')])
        self.assertEqual(code, 1)
        self.assertIn('ERRORS (11)', out)
        self.assertIn('WARNINGS (1)', out)
        self.assertIn('Summary: 11 errors, 1 warning', out)

    def test_exit_0_when_clean(self):
        code, out, _ = run_cli([os.path.join(SAMPLES, 'clean.html')])
        self.assertEqual(code, 0)
        self.assertIn('No issues found.', out)

    def test_json_output(self):
        code, out, _ = run_cli(['--json', os.path.join(SAMPLES, 'sample.html')])
        data = json.loads(out)
        self.assertEqual(code, 1)
        self.assertEqual(data['summary'], {'errors': 11, 'warnings': 1, 'total': 12})
        self.assertEqual(set(data['issues'][0]), {'rule', 'severity', 'wcag', 'message', 'line', 'element'})

    def test_warnings_alone_pass_unless_fail_on_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'w.html')
            with open(path, 'w') as fh:
                fh.write('<html lang="en"><head><title>T</title></head><body><h1>A</h1><h3>B</h3></body></html>')
            self.assertEqual(run_cli([path])[0], 0)
            self.assertEqual(run_cli(['--fail-on', 'warning', path])[0], 1)

    def test_terminal_escapes_in_the_page_are_neutralised(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'evil.html')
            with open(path, 'w') as fh:
                fh.write('<html lang="en"><head><title>T</title></head><body>'
                         '<img src="x.png" data-x="\x1b[31mRED\x07"><a href="/e\x1b]0;pwn\x07"></a></body></html>')
            code, out, _ = run_cli([path])
            self.assertEqual(code, 1)
            self.assertNotIn('\x1b', out)
            self.assertNotIn('\x07', out)
            self.assertIn('?[31mRED?', out)
            with open(path, 'w') as fh:
                fh.write('<html lang="en"><head><title>T</title></head><body>'
                         '<img src="a\u202egpj.png\u200b\u2028x"></body></html>')
            code, out, _ = run_cli([path])
            for bad in ('\u202e', '\u200b', '\u2028'):
                self.assertNotIn(bad, out)
            self.assertIn('a?gpj.png??x', out)
            _, jout, _ = run_cli(['--json', path])
            json.loads(jout)

    def test_missing_file_exits_2(self):
        code, _, err = run_cli(['/no/such/file.html'])
        self.assertEqual(code, 2)
        self.assertIn('a11ysweep:', err)

    def test_escapes_in_error_messages_are_neutralised(self):
        def boom(source):
            raise OSError(f'cannot fetch {source}: \x1b[31mreason\x07')
        original = a.load_source
        a.load_source = boom
        try:
            code, _, err = run_cli(['http://example.invalid/\x1b[31m'])
        finally:
            a.load_source = original
        self.assertEqual(code, 2)
        self.assertNotIn('\x1b', err)
        self.assertNotIn('\x07', err)
        self.assertIn('?[31mreason?', err)

    def test_unsupported_scheme_exits_2(self):
        code, _, err = run_cli(['ftp://example.com/x.html'])
        self.assertEqual(code, 2)
        self.assertIn('only http', err)

    def test_no_argument_is_a_usage_error(self):
        self.assertEqual(run_cli([])[0], 2)

    def test_list_rules(self):
        code, out, _ = run_cli(['--list-rules'])
        self.assertEqual(code, 0)
        for rule in a.RULES:
            self.assertIn(rule, out)


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = b'<html><head><title>T</title></head><body><img src="x.png"></body></html>'
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class UrlInput(unittest.TestCase):
    def test_audits_a_url(self):
        server = http.server.HTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            url = f'http://127.0.0.1:{server.server_port}/page'
            code, out, _ = run_cli(['--json', url])
        finally:
            server.shutdown()
            server.server_close()
        data = json.loads(out)
        self.assertEqual(code, 1)
        self.assertEqual(data['source'], url)
        self.assertEqual({i['rule'] for i in data['issues']}, {'img-alt', 'html-lang'})

    def test_unreachable_url_exits_2(self):
        code, _, err = run_cli(['http://127.0.0.1:9/'])
        self.assertEqual(code, 2)
        self.assertIn('cannot fetch', err)


class OddHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def do_GET(self):
        path = self.path
        if path == '/pdf':
            self.send_response(200)
            self.send_header('Content-Type', 'application/pdf')
            self.send_header('Content-Length', '4')
            self.end_headers()
            self.wfile.write(b'%PDF')
        elif path == '/ftp':
            self.send_response(302)
            self.send_header('Location', 'ftp://127.0.0.1:1/x')
            self.send_header('Content-Length', '0')
            self.end_headers()
        elif path == '/short':
            self.send_response(200)
            self.send_header('Content-Type', 'text/html')
            self.send_header('Content-Length', '5000')
            self.end_headers()
            self.wfile.write(b'<html>')
            self.wfile.flush()
            self.close_connection = True
        elif path == '/drip':
            self.send_response(200)
            self.send_header('Content-Type', 'text/html')
            self.end_headers()
            try:
                for _ in range(60):
                    self.wfile.write(b'<p>x</p>')
                    self.wfile.flush()
                    time.sleep(0.1)
            except OSError:
                pass
            self.close_connection = True

    def log_message(self, *args):
        pass


class UrlFailurePaths(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), OddHandler)
        cls.server.daemon_threads = True
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f'http://127.0.0.1:{cls.server.server_port}'

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def fail(self, path):
        code, out, err = run_cli([self.base + path])
        self.assertEqual(code, 2)
        self.assertEqual(out, '')
        self.assertEqual(err.count('\n'), 1)
        return err

    def test_non_html_content_type(self):
        self.assertIn('not HTML (content type application/pdf)', self.fail('/pdf'))

    def test_redirect_to_ftp_is_refused(self):
        self.assertIn('non-web address', self.fail('/ftp'))

    def test_truncated_body_is_an_error(self):
        self.assertIn('connection closed after 6 of 5000 bytes', self.fail('/short'))

    def test_slow_drip_hits_the_total_limit(self):
        original = a.FETCH_SECONDS
        a.FETCH_SECONDS = 0.5
        try:
            self.assertIn('took longer than', self.fail('/drip'))
        finally:
            a.FETCH_SECONDS = original

    def test_invalid_url_is_a_clear_error(self):
        code, _, err = run_cli(['http://exa mple.com/'])
        self.assertEqual(code, 2)
        self.assertIn('cannot fetch', err)


class LocalInput(unittest.TestCase):
    def test_binary_file_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'x.png')
            with open(path, 'wb') as fh:
                fh.write(b'\x89PNG\x00\x00\x00')
            code, _, err = run_cli([path])
        self.assertEqual(code, 2)
        self.assertIn('binary', err)

    def test_very_deep_nesting_does_not_overflow(self):
        html = '<html lang="en"><head><title>T</title></head><body>' + '<div>' * 50000 + 'x</body></html>'
        self.assertEqual(a.Audit(html).run(), [])

    def test_broken_pipe_is_quiet(self):
        class Closed(io.StringIO):
            def write(self, s):
                raise BrokenPipeError()

        real = sys.stdout
        sys.stdout = Closed()
        try:
            with mock.patch('os.dup2'):
                code = a.main([os.path.join(SAMPLES, 'clean.html')])
        finally:
            sys.stdout = real
        self.assertEqual(code, 0)


if __name__ == '__main__':
    unittest.main()
