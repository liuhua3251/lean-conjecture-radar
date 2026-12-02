"""Offline checks for the browser snapshot and its search/pagination model."""

import json
import shutil
import subprocess
import unittest
from html.parser import HTMLParser

from conjecture_radar.dashboard import render_html


class Page(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.scripts = {}
        self.resources = []
        self.current_script = None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == 'script':
            self.current_script = attributes.get('id', 'main')
            self.scripts[self.current_script] = ''
        if tag in {'script', 'img', 'iframe', 'link'}:
            self.resources.extend(attributes[key] for key in ('src', 'href') if key in attributes)

    def handle_data(self, data):
        if self.current_script:
            self.scripts[self.current_script] += data

    def handle_endtag(self, tag):
        if tag == 'script':
            self.current_script = None


class DashboardTests(unittest.TestCase):
    def test_untrusted_text_is_preserved_and_cannot_close_data_script(self):
        hostile = '</sCrIpT><img src=x onerror=alert(1)> & \u2028 theorem'
        page = Page(render_html({'issues': [{'title': hostile, 'body': 'unrelated raw source'}],
                                 'sources': {'github': {'detail': hostile, 'complete': False}}}))
        self.assertEqual(list(page.scripts), ['radar-data', 'radar-model', 'main'])
        self.assertEqual(page.resources, [])
        data = json.loads(page.scripts['radar-data'])
        self.assertEqual(data['issues'][0]['title'], hostile)
        self.assertEqual(data['issues'][0]['status'], 'unknown')
        self.assertNotIn('body', data['issues'][0])
        self.assertEqual(data['sources']['github']['detail'], hostile)

    def test_file_counts_and_proof_links_survive_projection(self):
        path = 'FormalConjectures/OEIS/12345.lean'
        proof = {'link': 'https://example.org/proof', 'conditional': True}
        fixture = {'scan': {'files': ['Empty.lean', path], 'declarations': [
            {'full_name': 'Example.x', 'path': path, 'line': 31, 'end_line': 38, 'lines': 8,
             'formal_proof': True, 'formal_proofs': [proof], 'category': 'research solved',
             'ams': [11, 5], 'sorry': True}]}}
        data = json.loads(Page(render_html(fixture)).scripts['radar-data'])
        self.assertEqual(data['files'][0]['count'], 0)
        self.assertEqual(data['files'][1], {'count': 1, 'path': path, 'topic': 'OEIS'})
        row = data['declarations'][0]
        self.assertEqual(row['topic'], 'OEIS')
        self.assertEqual(row['formal_proofs'], [proof])
        self.assertEqual(row['ams'], [11, 5])

    @unittest.skipUnless(shutil.which('node'), 'Node is optional for testing browser JavaScript')
    def test_browser_filter_pagination_and_link_rules(self):
        page = Page(render_html({}))
        checks = r'''
const assert = require('assert').strict;
const records = Array.from({length: 101}, (_, i) => ({
  title: 'Item ' + i, number: i + 1, topic: 'OEIS', category: 'research solved',
  status: 'review', ams: [5, 11], evidence: [{source: 'registry', text: 'Collision witness'}]
}));
const facets = {topic:'OEIS', category:'research solved', ams:'11', status:'review'};
assert.equal(filterRows(records, 'witness  #101', facets)[0].title, 'Item 100');
assert.equal(filterRows(records, 'missing', facets).length, 0);
assert.equal(filterRows(records, '', {...facets, ams:'1'}).length, 0);
assert.equal(filterRows(records, '', {...facets, status:'clear'}).length, 0);
assert.equal(pageOf(records, 1, 50).items[0].title, 'Item 50');
assert.equal(pageOf(records, 99, 50).items.length, 1);
assert.deepEqual(pageOf([], 18, 50), {count:1,index:0,items:[]});
for (const url of ['javascript:alert(1)', 'data:text/html,<x>', '//example.org/',
                   'file:///tmp/a', 'https://user:secret@example.org/', {}]) {
    assert.equal(safeLink(url), null);
}
assert.equal(safeLink('https://example.org/proof#L12'), 'https://example.org/proof#L12');
'''
        result = subprocess.run(['node'], input=page.scripts['radar-model'] + checks,
                                text=True, capture_output=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        syntax = subprocess.run(['node', '--check'], input=page.scripts['main'],
                                text=True, capture_output=True, check=False)
        self.assertEqual(syntax.returncode, 0, syntax.stderr)


if __name__ == '__main__':
    unittest.main()
